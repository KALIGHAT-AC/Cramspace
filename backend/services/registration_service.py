"""Email-verified public registration, isolated from ordinary login."""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, status
from pymongo.errors import DuplicateKeyError
from pymongo import ReturnDocument

from models.user import UserCreate, UserProfile
from services.email_service import EmailDeliveryError, SMTPEmailService
from services.user_service import UserService
from utils.auth import get_jwt_secret, hash_password
from utils.email_normalization import legacy_email_match, normalize_email

logger = logging.getLogger(__name__)

OTP_LIFETIME = timedelta(minutes=5)
REGISTRATION_LIFETIME = timedelta(minutes=30)
EMAIL_SEND_WINDOW = timedelta(hours=24)
RESEND_COOLDOWN = timedelta(seconds=60)
EMAIL_RESERVATION_LIFETIME = timedelta(minutes=2)
MAX_SENDS = 5
MAX_EMAIL_SENDS_PER_WINDOW = 5
MAX_ATTEMPTS = 5
PENDING_COLLECTION = "pending_registrations"


class RegistrationService:
    def __init__(self, db, email_service: SMTPEmailService | None = None):
        self.db = db
        self.pending = db[PENDING_COLLECTION]
        self.email_limits = db["registration_email_limits"]
        self.users = db.users
        self.user_service = UserService(db)
        self.email_service = email_service or SMTPEmailService()

    @staticmethod
    def _now() -> datetime:
        return datetime.now(timezone.utc)

    @staticmethod
    def _as_utc(value: datetime) -> datetime:
        # Motor/PyMongo defaults to decoding BSON dates as naive UTC values.
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)

    @staticmethod
    def _mask_email(email: str) -> str:
        local, _, domain = email.partition("@")
        return f"{local[:1]}***@{domain}"

    @staticmethod
    def _registration_hmac_secret() -> bytes:
        configured = os.environ.get("REGISTRATION_OTP_HMAC_SECRET")
        secret = configured.strip() if configured is not None else get_jwt_secret()
        if len(secret) < 32 or len(set(secret)) < 16:
            raise RuntimeError("REGISTRATION_OTP_HMAC_SECRET must be a stable high-entropy secret of at least 32 characters.")
        return secret.encode("utf-8")

    @staticmethod
    def _otp_hash(registration_id: str, email: str, otp: str) -> str:
        # A keyed digest prevents offline enumeration of the six-digit code if
        # the pending-registration collection is disclosed.
        key = hmac.new(
            RegistrationService._registration_hmac_secret(),
            b"cramspace-registration-otp-v1",
            hashlib.sha256,
        ).digest()
        message = f"{registration_id}\0{email}\0{otp}".encode("utf-8")
        return hmac.new(key, message, hashlib.sha256).hexdigest()

    @staticmethod
    def _email_rate_key(email: str) -> str:
        key = hmac.new(
            RegistrationService._registration_hmac_secret(),
            b"cramspace-registration-email-rate-v1",
            hashlib.sha256,
        ).digest()
        return hmac.new(key, email.encode("utf-8"), hashlib.sha256).hexdigest()

    async def _reserve_email_send(self, email: str, now: datetime) -> dict:
        """Reserve one rolling-window email slot before SMTP dispatch."""
        rate_key = self._email_rate_key(email)
        for _ in range(8):
            record = await self.email_limits.find_one({"_id": rate_key})
            if not record:
                try:
                    await self.email_limits.insert_one({
                        "_id": rate_key,
                        "sent_at": [],
                        "reservations": [],
                        "expires_at": now + EMAIL_SEND_WINDOW,
                    })
                    continue
                except DuplicateKeyError:
                    continue

            # Convert documents written by the prior send-count implementation
            # into rolling timestamps once, preserving their existing quota.
            if "sent_at" not in record:
                legacy_start = record.get("window_started_at", now)
                legacy_count = int(record.get("send_count", 0))
                retained = (
                    [self._as_utc(legacy_start)] * min(MAX_EMAIL_SENDS_PER_WINDOW, legacy_count)
                    if now - self._as_utc(legacy_start) < EMAIL_SEND_WINDOW else []
                )
                result = await self.email_limits.update_one(
                    {"_id": rate_key, "window_started_at": legacy_start, "send_count": legacy_count},
                    {
                        "$set": {"sent_at": retained, "reservations": [], "expires_at": now + EMAIL_SEND_WINDOW},
                        "$unset": {"window_started_at": "", "send_count": ""},
                    },
                )
                if getattr(result, "matched_count", 0) == 1:
                    continue
                continue

            cutoff = now - EMAIL_SEND_WINDOW
            sent_at = [self._as_utc(value) for value in record.get("sent_at", []) if self._as_utc(value) > cutoff]
            reservations = [
                item for item in record.get("reservations", [])
                if self._as_utc(item.get("expires_at", now)) > now
            ]
            cooldown_until = record.get("cooldown_until")
            if cooldown_until and self._as_utc(cooldown_until) > now:
                raise HTTPException(status_code=429, detail="Please wait before requesting another verification email.")
            if len(sent_at) + len(reservations) >= MAX_EMAIL_SENDS_PER_WINDOW:
                raise HTTPException(status_code=429, detail="Too many verification emails were requested. Try again later.")
            reservation_id = str(uuid.uuid4())
            updated_reservations = reservations + [{
                "reservation_id": reservation_id,
                "expires_at": now + EMAIL_RESERVATION_LIFETIME,
            }]
            result = await self.email_limits.update_one(
                {
                    "_id": rate_key,
                    "sent_at": record.get("sent_at", []),
                    "reservations": record.get("reservations", []),
                },
                {"$set": {
                    "sent_at": sent_at,
                    "reservations": updated_reservations,
                    "expires_at": now + EMAIL_SEND_WINDOW,
                }},
            )
            if getattr(result, "matched_count", 0) == 1:
                return {"rate_key": rate_key, "reservation_id": reservation_id}
        raise HTTPException(status_code=503, detail="Registration is busy. Please try again shortly.")

    async def _finish_email_reservation(self, reservation: dict, *, delivered: bool) -> None:
        """Commit a successful send or release a failed dispatch reservation."""
        now = self._now()
        for _ in range(8):
            record = await self.email_limits.find_one({"_id": reservation["rate_key"]})
            if not record:
                raise RuntimeError("Email rate reservation disappeared")
            old_reservations = record.get("reservations", [])
            found = any(item.get("reservation_id") == reservation["reservation_id"] for item in old_reservations)
            if not found:
                raise RuntimeError("Email rate reservation expired before finalization")
            reservations = [
                item for item in old_reservations
                if item.get("reservation_id") != reservation["reservation_id"]
                and self._as_utc(item.get("expires_at", now)) > now
            ]
            cutoff = now - EMAIL_SEND_WINDOW
            sent_at = [self._as_utc(value) for value in record.get("sent_at", []) if self._as_utc(value) > cutoff]
            if delivered:
                sent_at.append(now)
            result = await self.email_limits.update_one(
                {
                    "_id": reservation["rate_key"],
                    "sent_at": record.get("sent_at", []),
                    "reservations": old_reservations,
                },
                {"$set": {
                    "sent_at": sent_at,
                    "reservations": reservations,
                    # Failed dispatches do not consume a daily slot, but retain
                    # the established cooldown to prevent rapid SMTP retries.
                    "cooldown_until": now + RESEND_COOLDOWN,
                    "expires_at": now + EMAIL_SEND_WINDOW,
                }},
            )
            if getattr(result, "matched_count", 0) == 1:
                return
        raise RuntimeError("Email rate reservation could not be finalized")

    async def _finalize_email_reservation(self, reservation: dict, *, delivered: bool) -> None:
        try:
            await self._finish_email_reservation(reservation, delivered=delivered)
        except Exception as error:
            # Do not turn a dispatched OTP into a failed registration response.
            # The reservation remains counted for at most its two-minute lease,
            # which is conservative for quota safety; log no email/key data.
            logger.error("Registration email quota finalization deferred (%s)", type(error).__name__)

    @staticmethod
    def _generic_registration_response(email: str) -> dict:
        now = RegistrationService._now()
        return {
            "message": "If this registration can be completed, check the provided email for a verification code.",
            "registration_id": str(uuid.uuid4()),
            "email_hint": RegistrationService._mask_email(email),
            "otp_expires_at": (now + OTP_LIFETIME).isoformat(),
            "registration_expires_at": (now + REGISTRATION_LIFETIME).isoformat(),
            "resend_available_at": (now + RESEND_COOLDOWN).isoformat(),
            "expires_in_seconds": int(OTP_LIFETIME.total_seconds()),
            "resend_after_seconds": int(RESEND_COOLDOWN.total_seconds()),
        }

    @staticmethod
    def _registration_response(record: dict) -> dict:
        otp_expiry = RegistrationService._as_utc(record["otp_expires_at"])
        registration_expiry = RegistrationService._as_utc(record["registration_expires_at"])
        last_sent = RegistrationService._as_utc(record["last_sent_at"])
        return {
            "message": "If this registration can be completed, check the provided email for a verification code.",
            "registration_id": record["registration_id"],
            "email_hint": RegistrationService._mask_email(record["email"]),
            "otp_expires_at": otp_expiry.isoformat(),
            "registration_expires_at": registration_expiry.isoformat(),
            "resend_available_at": (last_sent + RESEND_COOLDOWN).isoformat(),
            "expires_in_seconds": max(0, int((otp_expiry - RegistrationService._now()).total_seconds())),
            "resend_after_seconds": max(0, int((last_sent + RESEND_COOLDOWN - RegistrationService._now()).total_seconds())),
        }

    async def recover(self, registration_id: str) -> dict:
        now = self._now()
        record = await self.pending.find_one({"registration_id": registration_id})
        if not record:
            return {"state": "unavailable"}
        if record.get("status") == "completed":
            return {"state": "completed"}
        if record.get("status") != "pending" or self._as_utc(record.get("registration_expires_at", now)) <= now:
            return {"state": "expired"}
        result = self._registration_response(record)
        result["state"] = "pending"
        return result

    async def _check_user_conflicts(self, email: str, username: str) -> bool:
        # New addresses are canonicalized to lowercase before writes. The
        # existing unique indexes remain authoritative against concurrent races.
        existing_email = await self.users.find_one({"normalized_email": email}, {"_id": 1})
        if not existing_email:
            existing_email = await self.users.find_one(legacy_email_match(email), {"_id": 1})
        existing_name = await self.users.find_one({"in_game_name": username}, {"_id": 1})
        return bool(existing_email or existing_name)

    async def initiate(self, user_data: UserCreate) -> dict:
        self.email_service.ensure_configured()
        email = normalize_email(user_data.email)
        user_data = UserCreate(email=email, in_game_name=user_data.in_game_name, password=user_data.password)
        if await self._check_user_conflicts(email, user_data.in_game_name):
            # Same status and response shape as an eligible request, but never
            # create a pending record or send mail for a known account/name.
            return self._generic_registration_response(email)
        now = self._now()
        existing = await self.pending.find_one({"_id": email})

        replace_query = None
        if existing:
            status_value = existing.get("status")
            expires_at = existing.get("registration_expires_at")
            expired = expires_at is not None and self._as_utc(expires_at) <= now

            if status_value == "pending" and not expired:
                # Re-initiation never rotates a code. The browser uses its
                # opaque registration ID with the separately rate-limited resend.
                return self._generic_registration_response(email)

            if status_value == "completed":
                # Completed rows from older deployments may remain after their
                # account was removed. Do not replace a completed row while its
                # account still exists, even if another conflict lookup raced.
                created_user_id = existing.get("created_user_id")
                if created_user_id and await self.users.find_one({"id": created_user_id}, {"_id": 1}):
                    return self._generic_registration_response(email)
                replace_query = {
                    "_id": email,
                    "registration_id": existing.get("registration_id"),
                    "status": "completed",
                    "created_user_id": created_user_id,
                }
            elif expired:
                # Compare against the observed registration identity and require
                # it to remain expired at the atomic replacement point.
                if not existing.get("registration_id"):
                    return self._generic_registration_response(email)
                replace_query = {
                    "_id": email,
                    "registration_id": existing["registration_id"],
                    "status": status_value,
                    "registration_expires_at": {"$lte": now},
                }
            else:
                # Unknown or malformed unexpired states are not safe to replace.
                return self._generic_registration_response(email)

        reservation = await self._reserve_email_send(email, now)

        registration_id = str(uuid.uuid4())
        otp = f"{secrets.randbelow(1_000_000):06d}"
        record = {
            "_id": email,
            "registration_id": registration_id,
            "email": email,
            "in_game_name": user_data.in_game_name,
            "password_hash": hash_password(user_data.password),
            "otp_hash": self._otp_hash(registration_id, email, otp),
            "otp_created_at": now,
            "otp_expires_at": now + OTP_LIFETIME,
            "otp_attempts": 0,
            "send_count": 1,
            "last_sent_at": now,
            "registration_expires_at": now + REGISTRATION_LIFETIME,
            "status": "pending",
            "created_at": now,
        }

        if replace_query:
            replacement_fields = {key: value for key, value in record.items() if key != "_id"}
            updated = await self.pending.find_one_and_update(
                replace_query,
                {"$set": replacement_fields, "$unset": {"created_user_id": "", "verified_at": ""}},
                return_document=ReturnDocument.AFTER,
            )
            if not updated:
                await self._finalize_email_reservation(reservation, delivered=False)
                # Another request changed or replaced the registration. Never
                # overwrite it or dispatch a code for the losing request.
                return self._generic_registration_response(email)
        else:
            try:
                await self.pending.insert_one(record)
            except DuplicateKeyError:
                # A concurrent request won the normalized-email key. It must
                # not replace the other registration's username or password.
                await self._finalize_email_reservation(reservation, delivered=False)
                return self._generic_registration_response(email)

        try:
            await self.email_service.send_registration_otp(email, user_data.in_game_name, otp, 5)
        except EmailDeliveryError:
            try:
                await self.pending.delete_one({"_id": email, "registration_id": registration_id, "status": "pending"})
            except Exception as error:
                logger.error("Failed registration cleanup after mail rejection (%s)", type(error).__name__)
            await self._finalize_email_reservation(reservation, delivered=False)
            logger.warning("Registration verification email delivery failed")
            raise HTTPException(status_code=503, detail="The verification email could not be sent. Retry this registration shortly.") from None
        await self._finalize_email_reservation(reservation, delivered=True)
        return self._registration_response(record)

    async def _send_new_code(self, existing: dict) -> dict:
        now = self._now()
        if existing.get("send_count", 0) >= MAX_SENDS:
            raise HTTPException(status_code=429, detail="The verification email limit was reached. Start again after this registration expires.")
        last_sent = existing.get("last_sent_at")
        if last_sent and now < self._as_utc(last_sent) + RESEND_COOLDOWN:
            retry_after = max(1, int((self._as_utc(last_sent) + RESEND_COOLDOWN - now).total_seconds()))
            raise HTTPException(status_code=429, detail=f"Please wait {retry_after} seconds before requesting another code.")

        reservation = await self._reserve_email_send(existing["email"], now)

        otp = None
        digest = None
        for _ in range(10):
            candidate = f"{secrets.randbelow(1_000_000):06d}"
            candidate_digest = self._otp_hash(existing["registration_id"], existing["email"], candidate)
            if candidate_digest != existing.get("otp_hash"):
                otp, digest = candidate, candidate_digest
                break
        if otp is None or digest is None:
            await self._finalize_email_reservation(reservation, delivered=False)
            raise HTTPException(status_code=503, detail="A new verification code could not be generated.")
        updated = await self.pending.find_one_and_update(
            {
                "_id": existing["_id"],
                "registration_id": existing["registration_id"],
                "status": "pending",
                "send_count": existing.get("send_count", 0),
                "last_sent_at": last_sent,
                "registration_expires_at": {"$gt": now},
            },
            {"$set": {
                "otp_hash": digest,
                "otp_created_at": now,
                "otp_expires_at": now + OTP_LIFETIME,
                "otp_attempts": 0,
                "last_sent_at": now,
            }, "$inc": {"send_count": 1}},
            return_document=ReturnDocument.AFTER,
        )
        if not updated:
            await self._finalize_email_reservation(reservation, delivered=False)
            raise HTTPException(status_code=429, detail="The registration changed. Wait before requesting another code.")
        try:
            await self.email_service.send_registration_otp(updated["email"], updated["in_game_name"], otp, 5)
        except EmailDeliveryError:
            await self.pending.update_one(
                {"_id": updated["_id"], "registration_id": updated["registration_id"], "otp_hash": digest},
                {"$set": {"otp_hash": existing.get("otp_hash"), "otp_created_at": existing.get("otp_created_at"),
                          "otp_expires_at": existing.get("otp_expires_at"), "otp_attempts": existing.get("otp_attempts", 0),
                          "last_sent_at": existing.get("last_sent_at"), "send_count": existing.get("send_count", 0)}})
            await self._finalize_email_reservation(reservation, delivered=False)
            logger.warning("Registration verification email delivery failed")
            raise HTTPException(status_code=503, detail="The verification email could not be sent. Retry after the resend cooldown.") from None
        await self._finalize_email_reservation(reservation, delivered=True)
        return self._registration_response(updated)

    async def resend(self, registration_id: str) -> dict:
        now = self._now()
        record = await self.pending.find_one({"registration_id": registration_id})
        if not record or record.get("status") != "pending" or self._as_utc(record.get("registration_expires_at", now)) <= now:
            raise HTTPException(status_code=410, detail="This registration has expired. Start registration again.")
        return await self._send_new_code(record)

    async def verify(self, registration_id: str, otp: str) -> UserProfile:
        record = await self.pending.find_one({"registration_id": registration_id})
        if not record:
            raise HTTPException(status_code=410, detail="This registration has expired. Start registration again.")
        # A completed registration is terminal. Do not turn a replayed code (or
        # even a different code with the same registration ID) into a fresh
        # authentication token. A user who lost the response can use normal login.
        if record.get("status") == "completed":
            raise HTTPException(status_code=410, detail="This registration has already been completed. Sign in to continue.")

        now = self._now()
        if record.get("status") != "pending" or self._as_utc(record.get("registration_expires_at", now)) <= now:
            raise HTTPException(status_code=410, detail="This registration has expired. Start registration again.")
        if self._as_utc(record.get("otp_expires_at", now)) <= now:
            raise HTTPException(status_code=410, detail="This code has expired. Request a new code.")
        if record.get("otp_attempts", 0) >= MAX_ATTEMPTS or not record.get("otp_hash"):
            raise HTTPException(status_code=429, detail="Too many incorrect codes. Request a new code.")

        submitted_hash = self._otp_hash(registration_id, record["email"], otp)
        if not hmac.compare_digest(record["otp_hash"], submitted_hash):
            new_attempts = record.get("otp_attempts", 0) + 1
            update = {"$inc": {"otp_attempts": 1}}
            if new_attempts >= MAX_ATTEMPTS:
                update["$unset"] = {"otp_hash": ""}
            result = await self.pending.update_one(
                {
                    "_id": record["_id"],
                    "registration_id": registration_id,
                    "status": "pending",
                    "otp_hash": record["otp_hash"],
                    "otp_attempts": record.get("otp_attempts", 0),
                    "otp_expires_at": {"$gt": now},
                },
                update,
            )
            if getattr(result, "matched_count", 0) != 1:
                raise HTTPException(status_code=409, detail="The verification code changed. Request the latest code and try again.")
            if new_attempts >= MAX_ATTEMPTS:
                raise HTTPException(status_code=429, detail="Too many incorrect codes. Request a new code.")
            raise HTTPException(status_code=400, detail="The verification code is incorrect.")

        client = getattr(self.db, "client", None)
        if client is None:
            raise HTTPException(status_code=503, detail="Registration could not be completed right now.")

        async def transaction_body(session):
            claim = await self.pending.update_one(
                {
                    "_id": record["_id"],
                    "registration_id": registration_id,
                    "status": "pending",
                    "otp_hash": record["otp_hash"],
                    "otp_attempts": record.get("otp_attempts", 0),
                    "otp_expires_at": {"$gt": self._now()},
                    "registration_expires_at": {"$gt": self._now()},
                },
                {"$set": {"status": "completed", "verified_at": self._now()}, "$unset": {"otp_hash": ""}},
                session=session,
            )
            if getattr(claim, "matched_count", 0) != 1:
                raise HTTPException(status_code=409, detail="This code was already used or has expired.")

            user_data = UserCreate(
                email=record["email"],
                in_game_name=record["in_game_name"],
                password="OtpVerifiedPasswordNotPersisted",
            )
            user = await self.user_service.create_user(
                user_data,
                session=session,
                email_verified=True,
                pre_hashed_password=record["password_hash"],
            )
            await self.pending.update_one(
                {"_id": record["_id"], "registration_id": registration_id, "status": "completed"},
                {"$set": {"created_user_id": user.id}},
                session=session,
            )
            return user

        try:
            session = await client.start_session()
            async with session:
                return await session.with_transaction(transaction_body)
        except HTTPException:
            raise
        except DuplicateKeyError:
            # Existing unique email/username indexes arbitrate concurrent
            # registrations; the encompassing transaction rolls back stats and
            # the pending-code claim when a competing account wins.
            raise HTTPException(
                status_code=409,
                detail="Registration could not be completed. Check the details or sign in to an existing account.",
            ) from None
        except Exception as error:
            # A transaction may have committed before a network error. Reconcile
            # read-only; never rerun account creation after an uncertain outcome.
            try:
                completed = await self.pending.find_one({"registration_id": registration_id, "status": "completed"})
                if completed and completed.get("created_user_id"):
                    user = await self.users.find_one({"id": completed["created_user_id"], "is_active": True})
                    if user:
                        return UserProfile(**user)
            except Exception as reconciliation_error:
                logger.error(
                    "Registration outcome reconciliation read failed (%s)",
                    type(reconciliation_error).__name__,
                )
            logger.error("Registration transaction failed or could not be reconciled (%s)", type(error).__name__)
            raise HTTPException(status_code=503, detail="Registration outcome could not be confirmed. Use this registration session and code status before trying again.") from None


async def get_registration_service() -> RegistrationService:
    from database.db import get_database
    from services.email_service import get_email_service

    database = await get_database()
    return RegistrationService(database, await get_email_service())
