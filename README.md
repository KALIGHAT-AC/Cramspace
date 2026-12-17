# 📘 CramSpace — Quiz & Learning Platform

> A quiz-based learning platform that helps users practice questions, track their performance, compete through leaderboards, and manage their learning experience.

## Overview

**CramSpace** is a web application built around quiz-based learning and user progress. It provides account authentication, quiz functionality, leaderboard competition, and a centralized user experience for managing learning activities.

The backend is powered by **FastAPI** and uses **MongoDB** for data persistence. The frontend communicates with the backend through API endpoints.

CramSpace includes account registration with email OTP verification, authentication, quiz features, administrative and developer routes, and ranking reward functionality.

> Leaderboard rewards are period-based. Reward availability depends on the configured weekly, monthly, and yearly ranking periods.

## Architecture

```text
                         User
                          │
                          ▼
                 ┌────────────────┐
                 │ React Frontend │
                 │   Web Client   │
                 └───────┬────────┘
                         │ HTTP API
                         ▼
                 ┌────────────────┐
                 │    FastAPI     │
                 │    Backend     │
                 └───────┬────────┘
                         │
          ┌──────────────┼───────────────┐
          ▼              ▼               ▼
   ┌────────────┐ ┌────────────┐ ┌──────────────┐
   │ Auth & OTP │ │ Quiz APIs  │ │ Admin /      │
   │ Services   │ │            │ │ Developer API│
   └────────────┘ └────────────┘ └──────────────┘
                         │
                         ▼
                 ┌────────────────┐
                 │    MongoDB     │
                 │   Database     │
                 └────────────────┘
```

## Key Features

- 🔐 User authentication and account registration
- ✉️ Email-based OTP verification during registration
- 🧠 Quiz and question functionality
- 🏆 Leaderboards and ranking-based competition
- 🎁 Weekly, monthly, and yearly leaderboard rewards
- 📬 Reward inbox and reward-claim experience
- ⚙️ Settings and Messages area
- 🛠️ Administrative and developer API routes
- 🖼️ Question-image upload support
- 📱 Mobile app download (Coming Soon)
- ⏳ Branded bootloader experience
- 🔒 Session persistence within the active browser tab

## Tech Stack

| Layer | Technologies |
|---|---|
| Frontend | React, Vite, JavaScript |
| Backend | Python, FastAPI |
| Database | MongoDB |
| Authentication | JWT-based authentication |
| Email Verification | SMTP, email OTP |
| API | REST-style HTTP API |
| Feedback | Formspree |
| Configuration & Secrets | Environment variables (`.env`) |
| Development & Testing | npm, Python tooling, frontend linting and tests, backend tests |

> This stack reflects the technologies identified from the project context. Confirm exact package names and versions against `frontend/package.json` and `backend/requirements.txt` before publishing.

## Project Structure

```text
CramSpace/
├── backend/
│   ├── routes/
│   │   ├── auth
│   │   ├── quiz
│   │   ├── admin
│   │   ├── developer
│   │   └── uploads/
│   │       └── question-images
│   ├── server.py
│   └── .env
│
├── frontend/
│   └── src/
│       ├── assets/
│       ├── components/
│       └── ...
│
├── mobile-download/
│   └── CramSpace-Mobile-App.txt
│
└── README.md
```

> This is a high-level structure. Refer to the repository for the complete directory and file layout.

## How It Works

1. A user opens the CramSpace web frontend.
2. The frontend communicates with the FastAPI backend through HTTP API requests.
3. Users can register and verify their account through email OTP.
4. Authentication is handled using JWT-based credentials.
5. Quiz-related operations are processed by the backend.
6. Application data is persisted in MongoDB.
7. Leaderboard periods are processed to determine rankings and rewards.
8. Users can view available rewards through the reward inbox and claim eligible rewards.

## Getting Started

### Prerequisites

The application requires:

- Node.js and npm
- Python 3
- MongoDB
- A configured email delivery provider for registration OTP emails
- The project source code

### Environment Configuration

Create or configure the backend `.env` file with the required settings.

```dotenv
MONGO_URL=
DB_NAME=cramspace
JWT_SECRET=
DEVELOPER_USER_IDS=

REGISTRATION_OTP_HMAC_SECRET=

EMAIL_PROVIDER=smtp
SMTP_HOST=
SMTP_PORT=
SMTP_FROM_EMAIL=
SMTP_USERNAME=
SMTP_PASSWORD=
SMTP_USE_TLS=
SMTP_USE_SSL=
```

> Never commit real credentials, JWT secrets, OTP HMAC secrets, or SMTP passwords to a public repository. Use a local `.env` file and provide a sanitized environment-variable template for contributors.

### Backend

```powershell
cd backend
pip install -r requirements.txt
.\venv\Scripts\activate
uvicorn server:app --reload
```

The backend uses **FastAPI** and exposes API routes under `/api`.

The default development CORS configuration supports local frontend origins, including ports **5173** and **3000**. Configure allowed origins as needed for your environment.

### Frontend

```powershell
cd frontend
npm install
npm run dev
```

The frontend is configured to communicate with the backend API. Verify the API base URL and environment configuration for your local setup.

### Email OTP

Registration OTP delivery requires an email provider and a dedicated `REGISTRATION_OTP_HMAC_SECRET`.

Staging continues to use its existing SMTP configuration. The provider defaults to `smtp`; set `EMAIL_PROVIDER=brevo` only in production to use Brevo's HTTPS transactional email API. For Render, add these backend environment variables:

```dotenv
EMAIL_PROVIDER=brevo
BREVO_API_KEY=<Brevo API key>
BREVO_FROM_EMAIL=<verified sender address>
BREVO_FROM_NAME=Cramspace
```

`BREVO_API_URL` is optional and defaults to `https://api.brevo.com/v3/smtp/email`; use it only when configuring a trusted Brevo-compatible endpoint. Do not set or change the staging SMTP variables to enable production delivery.

In Brevo, create an account, create a sender using the Gmail address you control, and complete the sender verification message sent to that mailbox. Enable transactional email sending in the account and create an API key. Brevo may rewrite a free Gmail sender to a Brevo-managed address to meet mailbox-provider requirements, so the visible From address may differ from the Gmail address. Keep API credentials only in the backend environment/secret store; never commit them or put them in frontend configuration. Brevo's account review, sending limits, and Gmail sender policies apply.

## Screenshots/Demo

### Main Application

_Add a screenshot of the main CramSpace interface here._

```markdown
![CramSpace Dashboard](screenshots/dashboard.png)
```

### Quiz Interface

_Add a screenshot of the quiz interface here._

```markdown
![CramSpace Quiz](screenshots/quiz1.png)
```
```markdown
![CramSpace Quiz](screenshots/quiz2.png)
```

### Leaderboard

_Add a screenshot of the leaderboard and rewards interface here._

```markdown
![CramSpace Leaderboard](screenshots/leaderboard.png)
```

## Leaderboards & Rewards

CramSpace supports ranking periods for:

- Weekly leaderboards
- Monthly leaderboards
- Yearly leaderboards

Reward processing is period-based. A period's start does not mean that its rewards are immediately available; rewards are expected after the relevant period closes and processing completes.

Users can review available rewards in the reward inbox and claim eligible rewards.

## Authentication & Session Handling

CramSpace uses JWT-based authentication.

The current frontend session behavior is designed to:

- Start a fresh tab session at the Login / Sign Up experience
- Preserve the authenticated session across refreshes within the same active tab
- Restore the saved user and supported view while validating the session with the backend
- Clear invalid or expired credentials
- Clear authentication state when the user logs out

Session restoration behavior may depend on browser session settings.

## API

The backend application is titled **Cramspace API**, version **1.0.0**.

| Route Group | Purpose |
|---|---|
| `/api/auth` | Authentication and registration |
| `/api/quiz` | Quiz-related operations |
| `/api/admin` | Administrative operations |
| `/api/developer` | Developer operations |
| `/api/uploads/question-images` | Question-image upload functionality |
| `/` | Root endpoint |
| Health endpoint | Application health check |

> Refer to the backend route definitions and API documentation for the exact endpoint paths, HTTP methods, request schemas, and response formats.

## Limitations

The exact feature availability and configuration depend on the current project implementation.

- SMTP configuration is required for email OTP delivery.
- MongoDB connectivity is required for persistent application data.
- Environment-specific API and frontend configuration may require adjustment on another machine.
- Leaderboard rewards are only available after their configured ranking periods close and processing occurs.
- The mobile app quick action provides a downloadable text file at present; it should not be described as a native app installer unless the downloadable artifact is changed.

## Safety & Security

- Keep `.env` files and credentials out of version control.
- Use strong, high-entropy secrets for JWT signing and OTP HMAC verification.
- Configure SMTP credentials securely.
- Restrict developer and administrative functionality to authorized accounts.
- Configure CORS origins for the intended deployment environment.
- Do not expose private user data or credentials in logs, screenshots, or public documentation.

## Future Scope

Potential improvements include:

- Expanded quiz analytics and learning-progress visualization
- Improved historical leaderboard insights
- Additional reward and achievement experiences
- Production deployment configuration and operational monitoring
- Expanded automated testing
- Further mobile application development
- Improved API documentation and contributor setup instructions

## License

_This project is licensed under the **MIT License**. See [LICENSE](./LICENSE) for details._

---

### Learn. Practice. Compete. Grow. 🚀

### Made with ❤️ by Soumyajit Ghosh
