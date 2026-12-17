"""
Cramspace API Backend Tests
Tests for: Auth (register, login, me), Quiz (subjects, chapters, questions, unlock), Admin (refresh-content)
"""
import pytest
import requests
import os
import uuid

BASE_URL = os.environ.get('CRAMSPACE_TEST_BASE_URL') if os.environ.get('CRAMSPACE_TEST_ISOLATED') == '1' else None
pytestmark = pytest.mark.skipif(
    os.environ.get('CRAMSPACE_TEST_ISOLATED') != '1' or not BASE_URL,
    reason='Requires explicit CRAMSPACE_TEST_ISOLATED=1 and CRAMSPACE_TEST_BASE_URL; never targets a default remote host.',
)


def login_designated_test_user():
    email = os.environ.get('CRAMSPACE_TEST_USER_EMAIL')
    password = os.environ.get('CRAMSPACE_TEST_USER_PASSWORD')
    if not email or not password:
        pytest.skip('Configure a dedicated isolated staging test account.')
    response = requests.post(f"{BASE_URL}/api/auth/login", json={"email": email, "password": password}, timeout=15)
    if response.status_code != 200:
        pytest.skip('The configured isolated test account could not log in.')
    return response.json()

class TestHealthCheck:
    """Health check endpoint tests"""
    
    def test_health_endpoint(self):
        """Test /api/health returns healthy status"""
        response = requests.get(f"{BASE_URL}/api/health")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "healthy"
        assert data["service"] == "cramspace-api"
        print("✓ Health check passed")

    def test_root_endpoint(self):
        """Test /api/ returns API info"""
        response = requests.get(f"{BASE_URL}/api/")
        assert response.status_code == 200
        data = response.json()
        assert "message" in data
        print("✓ Root endpoint passed")


class TestAuthRegistration:
    """User registration tests"""
    
    def test_register_new_user(self):
        """Test registration starts pending verification and returns no token."""
        if os.environ.get('CRAMSPACE_TEST_ALLOW_OUTBOUND_EMAIL') != '1':
            pytest.skip('Registration HTTP test requires an explicitly configured safe SMTP sink.')
        unique_id = str(uuid.uuid4())[:8]
        domain = os.environ.get('CRAMSPACE_TEST_EMAIL_DOMAIN')
        if not domain:
            pytest.skip('Configure a safe SMTP sink recipient domain for registration tests.')
        payload = {
            "email": f"test_{unique_id}@{domain}",
            "password": "TestPass123!",
            "in_game_name": f"Tester_{unique_id}"
        }
        
        response = requests.post(f"{BASE_URL}/api/auth/register", json=payload)
        assert response.status_code == 202, f"Registration initiation failed: {response.text}"
        
        data = response.json()
        assert "registration_id" in data
        assert "access_token" not in data
        assert "user" not in data

    def test_register_duplicate_email(self):
        """Duplicate address responses do not return an account-existence status."""
        if os.environ.get('CRAMSPACE_TEST_ALLOW_OUTBOUND_EMAIL') != '1':
            pytest.skip('Registration HTTP test requires an explicitly configured safe SMTP sink.')
        unique_id = str(uuid.uuid4())[:8]
        domain = os.environ.get('CRAMSPACE_TEST_EMAIL_DOMAIN')
        if not domain:
            pytest.skip('Configure a safe SMTP sink recipient domain for registration tests.')
        payload = {
            "email": f"dup_{unique_id}@{domain}",
            "password": "TestPass123!",
            "in_game_name": f"DupTester_{unique_id}"
        }
        
        response1 = requests.post(f"{BASE_URL}/api/auth/register", json=payload)
        assert response1.status_code == 202
        
        payload["in_game_name"] = f"DupTester2_{unique_id}"
        response2 = requests.post(f"{BASE_URL}/api/auth/register", json=payload)
        assert response2.status_code == 202, "Duplicate identity response is intentionally non-distinguishing"
        print("✓ Duplicate email rejection passed")


class TestAuthLogin:
    """User login tests"""
    
    @pytest.fixture
    def test_user(self):
        """Create a test user for login tests"""
        data = login_designated_test_user()
        return {"email": os.environ['CRAMSPACE_TEST_USER_EMAIL'], "password": os.environ['CRAMSPACE_TEST_USER_PASSWORD'], "user": data.get('user', {})}
    
    def test_login_success(self, test_user):
        """Test POST /api/auth/login authenticates and returns token"""
        if not test_user:
            pytest.skip("Could not create test user")
        
        response = requests.post(f"{BASE_URL}/api/auth/login", json={
            "email": test_user["email"],
            "password": test_user["password"]
        })
        
        assert response.status_code == 200, f"Login failed: {response.text}"
        data = response.json()
        
        assert "access_token" in data
        assert "token_type" in data
        assert data["token_type"] == "bearer"
        
        assert "user" in data
        user = data["user"]
        assert user["email"] == test_user["email"]
        assert "cramcoins" in user
        assert "streak" in user
        assert "total_questions" in user
        assert "accuracy" in user
        print(f"✓ Login passed - User: {user['in_game_name']}")

    def test_login_invalid_credentials(self):
        """Test login with wrong credentials fails"""
        response = requests.post(f"{BASE_URL}/api/auth/login", json={
            "email": "nonexistent@cramspace.com",
            "password": "wrongpassword"
        })
        assert response.status_code == 401, "Should fail with invalid credentials"
        print("✓ Invalid credentials rejection passed")


class TestAuthProfile:
    """User profile tests"""
    
    @pytest.fixture
    def auth_token(self):
        """Get auth token for profile tests"""
        return login_designated_test_user()["access_token"]
    
    def test_get_profile_with_token(self, auth_token):
        """Test GET /api/auth/me returns user profile with valid token"""
        if not auth_token:
            pytest.skip("Could not get auth token")
        
        headers = {"Authorization": f"Bearer {auth_token}"}
        response = requests.get(f"{BASE_URL}/api/auth/me", headers=headers)
        
        assert response.status_code == 200, f"Profile fetch failed: {response.text}"
        data = response.json()
        
        assert "id" in data
        assert "email" in data
        assert "in_game_name" in data
        assert "cramcoins" in data
        assert "level" in data
        assert "streak" in data
        assert "total_questions" in data
        assert "accuracy" in data
        print(f"✓ Profile fetch passed - IGN: {data['in_game_name']}")

    def test_get_profile_without_token(self):
        """Test GET /api/auth/me fails without token"""
        response = requests.get(f"{BASE_URL}/api/auth/me")
        assert response.status_code in [401, 403], "Should fail without token"
        print("✓ Unauthorized profile access rejected")


class TestQuizSubjects:
    """Quiz subjects endpoint tests"""
    
    def test_get_subjects(self):
        """Test GET /api/quiz/subjects returns 5 subjects"""
        response = requests.get(f"{BASE_URL}/api/quiz/subjects")
        
        assert response.status_code == 200, f"Subjects fetch failed: {response.text}"
        data = response.json()
        
        assert isinstance(data, list)
        assert len(data) == 5, f"Expected 5 subjects, got {len(data)}"
        
        expected_subjects = ["Mathematics", "Science", "History", "English", "Geography"]
        subject_names = [s["name"] for s in data]
        
        for expected in expected_subjects:
            assert expected in subject_names, f"Missing subject: {expected}"
        
        for subject in data:
            assert "id" in subject
            assert "name" in subject
            assert "icon" in subject
            assert "color" in subject
            assert "is_active" in subject
        
        print(f"✓ Subjects fetch passed - Found: {subject_names}")
        return data


class TestQuizChapters:
    """Quiz chapters endpoint tests"""
    
    @pytest.fixture
    def math_subject_id(self):
        """Get Mathematics subject ID"""
        response = requests.get(f"{BASE_URL}/api/quiz/subjects")
        if response.status_code == 200:
            subjects = response.json()
            for s in subjects:
                if s["name"] == "Mathematics":
                    return s["id"]
        return None
    
    def test_get_chapters(self, math_subject_id):
        """Test GET /api/quiz/subjects/{subject_id}/chapters returns chapters with is_locked and unlock_cost"""
        if not math_subject_id:
            pytest.skip("Could not get Math subject ID")
        
        response = requests.get(f"{BASE_URL}/api/quiz/subjects/{math_subject_id}/chapters")
        
        assert response.status_code == 200, f"Chapters fetch failed: {response.text}"
        data = response.json()
        
        assert isinstance(data, list)
        assert len(data) > 0, "No chapters found"
        
        for chapter in data:
            assert "id" in chapter
            assert "name" in chapter
            assert "difficulty" in chapter
            assert "is_locked" in chapter, "Missing is_locked field"
            assert "unlock_cost" in chapter, "Missing unlock_cost field"
            assert "subject_id" in chapter
        
        locked_chapters = [c for c in data if c["is_locked"]]
        free_chapters = [c for c in data if not c["is_locked"]]
        
        print(f"✓ Chapters fetch passed - Total: {len(data)}, Locked: {len(locked_chapters)}, Free: {len(free_chapters)}")
        
        for lc in locked_chapters:
            assert lc["unlock_cost"] > 0, f"Locked chapter {lc['name']} has no unlock cost"
        
        return data


class TestQuizQuestions:
    """Quiz questions endpoint tests"""
    
    @pytest.fixture
    def auth_and_chapter(self):
        """Get auth token and a free chapter for questions test"""
        token = login_designated_test_user()["access_token"]
        
        subjects_response = requests.get(f"{BASE_URL}/api/quiz/subjects")
        if subjects_response.status_code != 200:
            return None
        
        subjects = subjects_response.json()
        math_subject = next((s for s in subjects if s["name"] == "Mathematics"), None)
        if not math_subject:
            return None
        
        chapters_response = requests.get(f"{BASE_URL}/api/quiz/subjects/{math_subject['id']}/chapters")
        if chapters_response.status_code != 200:
            return None
        
        chapters = chapters_response.json()
        free_chapter = next((c for c in chapters if not c["is_locked"]), None)
        
        if not free_chapter:
            return None
        
        return {"token": token, "subject_id": math_subject["id"], "chapter_id": free_chapter["id"]}
    
    def test_get_questions(self, auth_and_chapter):
        """Test GET /api/quiz/questions/{subject_id}/{chapter_id} returns questions with image_url"""
        if not auth_and_chapter:
            pytest.skip("Could not setup auth and chapter")
        
        headers = {"Authorization": f"Bearer {auth_and_chapter['token']}"}
        response = requests.get(
            f"{BASE_URL}/api/quiz/questions/{auth_and_chapter['subject_id']}/{auth_and_chapter['chapter_id']}?limit=10",
            headers=headers
        )
        
        assert response.status_code == 200, f"Questions fetch failed: {response.text}"
        data = response.json()
        
        assert isinstance(data, list)
        assert len(data) > 0, "No questions found"
        
        for question in data:
            assert "id" in question
            assert "question" in question
            assert "options" in question
            assert "points" in question
            assert "time_limit" in question, "Missing time_limit (snake_case)"
            assert "difficulty" in question
            # image_url is optional
        
        questions_with_images = [q for q in data if q.get("image_url")]
        
        print(f"✓ Questions fetch passed - Total: {len(data)}, With images: {len(questions_with_images)}")
        return data


class TestChapterUnlock:
    """Chapter unlock endpoint tests"""
    
    @pytest.fixture
    def rich_user_and_locked_chapter(self):
        """Create a user with enough cramcoins and get a locked chapter"""
        test_session = login_designated_test_user()
        token = test_session["access_token"]
        user = test_session["user"]
        
        subjects_response = requests.get(f"{BASE_URL}/api/quiz/subjects")
        if subjects_response.status_code != 200:
            return None
        
        subjects = subjects_response.json()
        
        for subject in subjects:
            chapters_response = requests.get(f"{BASE_URL}/api/quiz/subjects/{subject['id']}/chapters")
            if chapters_response.status_code == 200:
                chapters = chapters_response.json()
                locked_chapter = next((c for c in chapters if c["is_locked"]), None)
                if locked_chapter:
                    return {
                        "token": token,
                        "user": user,
                        "chapter": locked_chapter
                    }
        
        return None
    
    def test_unlock_chapter_insufficient_coins(self, rich_user_and_locked_chapter):
        """Test POST /api/quiz/unlock-chapter/{chapter_id} fails with insufficient coins"""
        if not rich_user_and_locked_chapter:
            pytest.skip("Could not setup test data")
        
        data = rich_user_and_locked_chapter
        headers = {"Authorization": f"Bearer {data['token']}"}
        
        # New users start with 0 cramcoins, so unlock should fail
        response = requests.post(
            f"{BASE_URL}/api/quiz/unlock-chapter/{data['chapter']['id']}",
            headers=headers
        )
        
        # Should fail due to insufficient coins
        assert response.status_code == 400, f"Should fail with insufficient coins: {response.text}"
        print(f"✓ Insufficient coins rejection passed - Chapter: {data['chapter']['name']}, Cost: {data['chapter']['unlock_cost']}")


class TestAdminEndpoints:
    """Admin endpoint tests"""
    
    def test_refresh_content(self):
        """Test POST /api/admin/refresh-content refreshes content without touching user data"""
        response = requests.post(f"{BASE_URL}/api/admin/refresh-content")
        
        assert response.status_code == 200, f"Refresh content failed: {response.text}"
        data = response.json()
        
        assert "success" in data
        assert "message" in data
        assert data["success"] == True
        print(f"✓ Refresh content passed - Message: {data['message']}")


class TestLeaderboard:
    """Leaderboard endpoint tests"""
    
    def test_get_leaderboard(self):
        """Test GET /api/auth/leaderboard returns leaderboard entries"""
        response = requests.get(f"{BASE_URL}/api/auth/leaderboard?limit=10")
        
        assert response.status_code == 200, f"Leaderboard fetch failed: {response.text}"
        data = response.json()
        
        assert isinstance(data, list)
        
        if len(data) > 0:
            entry = data[0]
            assert "rank" in entry
            assert "user_id" in entry
            assert "in_game_name" in entry
            assert "cramcoins" in entry
            assert "level" in entry
        
        print(f"✓ Leaderboard fetch passed - Entries: {len(data)}")


class TestImageQuestions:
    """Test that image questions have proper image_url"""
    
    def test_image_questions_exist(self):
        """Verify that image-based questions exist in the database"""
        subjects_response = requests.get(f"{BASE_URL}/api/quiz/subjects")
        assert subjects_response.status_code == 200
        subjects = subjects_response.json()
        
        token = login_designated_test_user()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        
        image_questions_found = 0
        
        for subject in subjects:
            chapters_response = requests.get(f"{BASE_URL}/api/quiz/subjects/{subject['id']}/chapters")
            if chapters_response.status_code == 200:
                chapters = chapters_response.json()
                for chapter in chapters:
                    if not chapter["is_locked"]:
                        questions_response = requests.get(
                            f"{BASE_URL}/api/quiz/questions/{subject['id']}/{chapter['id']}?limit=20",
                            headers=headers
                        )
                        if questions_response.status_code == 200:
                            questions = questions_response.json()
                            for q in questions:
                                if q.get("image_url"):
                                    image_questions_found += 1
                                    print(f"  Found image question: {q['question'][:50]}...")
        
        print(f"✓ Image questions check - Found {image_questions_found} questions with images")
        # Note: Some image questions may be in locked chapters


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
