# Cramspace - Gamified Interactive Learning Platform

## Original Problem Statement
Build a gamified interactive learning platform called "Cramspace" with:
- **Core Mechanics**: Cramcoins (currency), questions with timer, points for correct answers, leaderboard, daily quests, daily streak, achievements
- **Content**: Subjects, chapters, and questions (including image-based). Some chapters locked requiring Cramcoin purchase
- **User Identity**: Unique "In Game Name" (IGN) displayed everywhere instead of email
- **Auth**: Sign up / Log in with persistent sessions. Guest Mode available
- **Theme**: Bushy green and black with white text, card-pack style options
- **Contact**: Formspree form with YOURURL placeholder, auto-fills IGN
- **Backend**: FastAPI + MongoDB (user originally wanted Django, accepted FastAPI)
- **Dynamic Content**: Content updates (questions, chapters, milestones) must auto-reflect for all users without damaging individual records/progress/balances

## Tech Stack
- **Frontend**: React 18, Tailwind CSS, Shadcn/UI, Lucide React icons
- **Backend**: FastAPI, Motor (async MongoDB driver)
- **Database**: MongoDB
- **Auth**: JWT (7-day expiry), bcrypt password hashing
- **3rd Party**: Formspree (contact form, using YOURURL placeholder)

## Architecture
```
/app
├── frontend/src/
│   ├── components/ (AuthForm, Dashboard, QuizInterface, QuizResults, Leaderboard, Profile, ContactForm, Header)
│   ├── services/api.js (Axios with auth interceptor)
│   ├── App.js (state management, routing)
│   └── index.css (green/black theme variables)
├── backend/
│   ├── models/ (user.py, quiz.py)
│   ├── routes/ (auth.py, quiz.py, admin.py)
│   ├── services/ (user_service.py, quiz_service.py, data_service.py)
│   ├── database/db.py
│   ├── utils/auth.py
│   └── server.py
```

## DB Schema
- `users`: id, ign, email, hashed_password, cramcoins, level, streak, total_questions, correct_answers, unlocked_chapters[], achievements[]
- `subjects`: id, name, icon, color
- `chapters`: id, subject_id, name, difficulty, is_locked, unlock_cost, questions_count
- `questions`: id, subject_id, chapter_id, question, options[], correct_answer, points, time_limit, image_url (nullable)
- `content_meta`: key, version (content versioning for safe refresh)

## Content Versioning System
Content data (subjects, chapters, questions) is versioned via `CONTENT_VERSION` in `data_service.py`. When bumped:
- Only content collections are dropped and re-seeded
- User collections (users, user_stats, quiz_attempts, daily_quests) are NEVER touched
- Admin endpoint: `POST /api/admin/refresh-content` for force-refresh

## What's Implemented (April 2026)
- [x] Full auth system (register, login, JWT, persistent sessions)
- [x] Guest Mode (bypasses auth, uses mock quiz data)
- [x] 5 subjects, 15 chapters (7 locked), 47 questions (7 image-based)
- [x] Quiz flow with timer, points, card-style answer options
- [x] Image question display in quiz interface
- [x] Locked chapter system with unlock dialog and Cramcoin deduction
- [x] Leaderboard (sorted by Cramcoins)
- [x] Daily quests system
- [x] Contact form (green/black theme, Formspree YOURURL placeholder)
- [x] Content versioning for safe data refresh
- [x] Green/black theme throughout with Lucide icons

## API Endpoints
- `POST /api/auth/register` - Register user
- `POST /api/auth/login` - Login user
- `GET /api/auth/me` - Get profile (authenticated)
- `GET /api/auth/leaderboard` - Global leaderboard
- `GET /api/quiz/subjects` - All subjects
- `GET /api/quiz/subjects/{id}/chapters` - Chapters for subject
- `GET /api/quiz/questions/{subject_id}/{chapter_id}` - Quiz questions (authenticated)
- `POST /api/quiz/submit` - Submit quiz answers
- `POST /api/quiz/unlock-chapter/{id}` - Unlock chapter with Cramcoins
- `GET /api/quiz/chapter-access/{id}` - Check chapter access
- `GET /api/quiz/daily-quests` - Daily quests
- `POST /api/admin/initialize-sample-data` - Init/update content
- `POST /api/admin/refresh-content` - Force refresh content

## Backlog / Future Tasks
- P1: Verify multi-user stats isolation (leaderboard, quests, streaks)
- P1: Verify Guest Mode quiz flow end-to-end with mock data
- P2: Output full tech stack list to user at project end
- P2: Remove obsolete /app/frontend/src/data/mockData.js
- P2: Add more questions per chapter for variety
