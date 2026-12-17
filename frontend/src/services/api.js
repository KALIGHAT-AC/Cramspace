import axios from 'axios';
import { normalizeRewardPagination } from './rewardPagination.mjs';
import { extractApiErrorMessage } from './apiError.mjs';
import { hasPendingDeletion } from './accountDeletionRecovery.mjs';

const BACKEND_URL = (import.meta.env.VITE_BACKEND_URL || 'http://localhost:8000').replace(/\/$/, '');
const API_BASE = `${BACKEND_URL}/api`; 
const MOBILE_APP_DOWNLOAD_URL = `${API_BASE}/mobile-app/download`;

export const resolveQuestionImageUrl = (imageUrl) => {
  if (!imageUrl) return '';
  if (imageUrl.startsWith('/api/uploads/question-images/')) return `${BACKEND_URL}${imageUrl}`;
  return imageUrl;
};

export const resolveProfilePictureUrl = (imageUrl) => {
  if (!imageUrl) return '';
  if (imageUrl.startsWith('/api/uploads/profile-pictures/')) return `${BACKEND_URL}${imageUrl}`;
  return imageUrl;
};

const api = axios.create({
  baseURL: API_BASE,
  headers: {
    'Content-Type': 'application/json',
  },
});

api.interceptors.request.use(
  (config) => {
    const token = localStorage.getItem('cramspace_token');
    if (token) {
      config.headers.Authorization = `Bearer ${token}`;
    }
    return config;
  },
  (error) => {
    return Promise.reject(error);
  }
);

api.interceptors.response.use(
  (response) => response,
  (error) => {
    let pendingDeletionRecovery = false;
    try { pendingDeletionRecovery = hasPendingDeletion(window.sessionStorage); } catch { /* Keep normal auth handling if storage is unavailable. */ }
    const isDeletionRecoveryRequest = pendingDeletionRecovery && (
      (error.config?.method?.toLowerCase() === 'delete' && error.config?.url === '/auth/me') ||
      (error.config?.method?.toLowerCase() === 'get' &&
        (error.config?.url === '/auth/me' || error.config?.url === '/developer/me'))
    );
    // Only trigger the hard redirect if it's a 401 AND we are NOT trying to log in or register
    if (
      error.response?.status === 401 && 
      !error.config?.url?.includes('/auth/login') &&
      !error.config?.url?.includes('/auth/register') &&
      !isDeletionRecoveryRequest
    ) {
      // Clear token and redirect to login
      localStorage.removeItem('cramspace_token');
      localStorage.removeItem('cramspace_user');
      window.location.href = '/';
    }

    // FastAPI validation details can be arrays of objects. Normalize these
    // before constructing Error, which would otherwise stringify as [object Object].
    const apiError = new Error(extractApiErrorMessage(error));
    apiError.status = error.response?.status;
    apiError.data = error.response?.data;
    apiError.code = error.code;
    return Promise.reject(apiError);
  }
);

export const authAPI = {
  downloadMobileApp: () => {
    const link = document.createElement('a');
    link.href = MOBILE_APP_DOWNLOAD_URL;
    link.rel = 'noopener';
    link.style.display = 'none';
    document.body.appendChild(link);
    link.click();
    link.remove();
  },
  login: async (email, password) => {
    const response = await api.post('/auth/login', { email, password });
    return response.data;
  },
  
  register: async (email, password, inGameName) => {
    const response = await api.post('/auth/register', { 
      email, 
      password, 
      in_game_name: inGameName 
    });
    return response.data;
  },

  verifyRegistration: async (registrationId, otp) => {
    const response = await api.post('/auth/register/verify', {
      registration_id: registrationId,
      otp,
    });
    return response.data;
  },

  resendRegistrationOtp: async (registrationId) => {
    const response = await api.post('/auth/register/resend', { registration_id: registrationId });
    return response.data;
  },

  recoverRegistration: async (registrationId) => {
    const response = await api.post('/auth/register/recover', { registration_id: registrationId });
    return response.data;
  },
  
  getProfile: async () => {
    const response = await api.get('/auth/me');
    return response.data;
  },

  deleteCurrentAccount: async (payload) => (await api.delete('/auth/me', { data: payload })).data,

  uploadProfilePicture: async (file, onUploadProgress) => {
    const formData = new FormData();
    formData.append('file', file);
    return (await api.post('/auth/me/profile-picture', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
      onUploadProgress,
    })).data;
  },

  removeProfilePicture: async () => (await api.delete('/auth/me/profile-picture')).data,
  
  getLeaderboard: async (limit = 50, skip = 0) => {
    const response = await api.get(`/auth/leaderboard?limit=${limit}&skip=${skip}`);
    return response.data;
  },
  
  getUserRank: async (userId) => {
    const response = await api.get(`/auth/rank/${userId}`);
    return response.data;
  },

  getPeriodLeaderboard: async (periodType, limit = 50, skip = 0) =>
    (await api.get(`/auth/leaderboards/${encodeURIComponent(periodType)}?limit=${limit}&skip=${skip}`)).data,

  getMyLeaderboardRewards: async (limit = 50, skip = 0) => {
    const pagination = normalizeRewardPagination(limit, skip);
    const params = new URLSearchParams({ limit: String(pagination.limit), skip: String(pagination.skip) });
    return (await api.get(`/auth/me/leaderboard-rewards?${params.toString()}`)).data;
  },

  getMyLeaderboardReward: async (rewardId) =>
    (await api.get(`/auth/me/leaderboard-rewards/${encodeURIComponent(rewardId)}`)).data,

  markMyLeaderboardRewardRead: async (rewardId) =>
    (await api.patch(`/auth/me/leaderboard-rewards/${encodeURIComponent(rewardId)}/read`)).data,

  claimMyLeaderboardReward: async (rewardId) =>
    (await api.post(`/auth/me/leaderboard-rewards/${encodeURIComponent(rewardId)}/claim`)).data,
};

export const quizAPI = {
  getSubjects: async () => {
    const response = await api.get('/quiz/subjects');
    return response.data;
  },
  
  getChapters: async (subjectId) => {
    const response = await api.get(`/quiz/subjects/${subjectId}/chapters`);
    return response.data;
  },
  
  getQuestions: async (subjectId, chapterId, limit = 10) => {
    const response = await api.get(`/quiz/questions/${subjectId}/${chapterId}?limit=${limit}`);
    return response.data;
  },
  
  submitQuiz: async (quizAttemptId, answers, totalTime) => {
    const response = await api.post('/quiz/submit', {
      quiz_attempt_id: quizAttemptId,
      answers,
      total_time: totalTime
    });
    return response.data;
  },
  
  getDailyQuests: async () => {
    const response = await api.get('/quiz/daily-quests');
    return response.data;
  },

  claimDailyQuest: async (questId) => {
    const response = await api.post(`/quiz/daily-quests/${encodeURIComponent(questId)}/claim`);
    return response.data;
  },

  claimDailyBonus: async () => {
    const response = await api.post('/quiz/daily-quests/bonus/claim');
    return response.data;
  },
  
  unlockChapter: async (chapterId) => {
    const response = await api.post(`/quiz/unlock-chapter/${chapterId}`);
    return response.data;
  },
  
  checkChapterAccess: async (chapterId) => {
    const response = await api.get(`/quiz/chapter-access/${chapterId}`);
    return response.data;
  }
};

export const adminAPI = {
  initializeSampleData: async () => {
    const response = await api.post('/admin/initialize-sample-data');
    return response.data;
  }
};

// Private developer APIs all use the same bearer-token Axios client and keep
// authorization enforcement on the FastAPI backend.
const queryString = (params = {}) => {
  const query = new URLSearchParams();
  Object.entries(params).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== '') query.set(key, String(value));
  });
  return query.toString();
};

export const developerAPI = {
  verify: async () => (await api.get('/developer/me')).data,
  listUsers: async (params = {}) => (await api.get(`/developer/users?${queryString(params)}`)).data,
  createUser: async (payload) => (await api.post('/developer/users', payload)).data,
  getUser: async (userId) => (await api.get(`/developer/users/${encodeURIComponent(userId)}`)).data,
  deleteUser: async (userId, payload) => (await api.delete(`/developer/users/${encodeURIComponent(userId)}`, { data: payload })).data,
  adjustUserLevel: async (userId, payload) => (await api.post(`/developer/users/${encodeURIComponent(userId)}/level-adjustments`, payload)).data,
  getQuizHistory: async (userId, params = {}) => (await api.get(`/developer/users/${encodeURIComponent(userId)}/quiz-history?${queryString(params)}`)).data,
  getCramcoinHistory: async (userId, params = {}) => (await api.get(`/developer/users/${encodeURIComponent(userId)}/cramcoin-history?${queryString(params)}`)).data,
  adjustCramcoins: async (userId, payload) => (await api.post(`/developer/users/${encodeURIComponent(userId)}/cramcoin-adjustments`, payload)).data,
  getCramcoinAdjustments: async (userId, params = {}) => (await api.get(`/developer/users/${encodeURIComponent(userId)}/cramcoin-adjustments?${queryString(params)}`)).data,
  getChapterAccessHistory: async (userId, params = {}) => (await api.get(`/developer/users/${encodeURIComponent(userId)}/chapter-access-history?${queryString(params)}`)).data,
  grantChapter: async (userId, payload) => (await api.post(`/developer/users/${encodeURIComponent(userId)}/chapter-grants`, payload)).data,
  revokeChapter: async (userId, chapterId, payload) => (await api.delete(`/developer/users/${encodeURIComponent(userId)}/chapter-grants/${encodeURIComponent(chapterId)}`, { data: payload })).data,
  listSubjects: async (params = {}) => (await api.get(`/developer/subjects?${queryString(params)}`)).data,
  getSubject: async (subjectId) => (await api.get(`/developer/subjects/${encodeURIComponent(subjectId)}`)).data,
  createSubject: async (payload) => (await api.post('/developer/subjects', payload)).data,
  updateSubject: async (subjectId, payload) => (await api.patch(`/developer/subjects/${encodeURIComponent(subjectId)}`, payload)).data,
  listChapters: async (params = {}) => (await api.get(`/developer/chapters?${queryString(params)}`)).data,
  getChapter: async (chapterId) => (await api.get(`/developer/chapters/${encodeURIComponent(chapterId)}`)).data,
  createChapter: async (payload) => (await api.post('/developer/chapters', payload)).data,
  updateChapter: async (chapterId, payload) => (await api.patch(`/developer/chapters/${encodeURIComponent(chapterId)}`, payload)).data,
  listQuestions: async (params = {}) => (await api.get(`/developer/questions?${queryString(params)}`)).data,
  getQuestion: async (questionId) => (await api.get(`/developer/questions/${encodeURIComponent(questionId)}`)).data,
  createQuestion: async (payload) => (await api.post('/developer/questions', payload)).data,
  updateQuestion: async (questionId, payload) => (await api.patch(`/developer/questions/${encodeURIComponent(questionId)}`, payload)).data,
  setQuestionActive: async (questionId, active, payload) => (await api.post(`/developer/questions/${encodeURIComponent(questionId)}/${active ? 'activate' : 'deactivate'}`, payload)).data,
  getQuestionVersions: async (questionId) => (await api.get(`/developer/questions/${encodeURIComponent(questionId)}/versions`)).data,
  uploadQuestionImage: async (file, onUploadProgress) => {
    const formData = new FormData();
    formData.append('file', file);
    return (await api.post('/developer/question-images', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
      onUploadProgress,
    })).data;
  },
};

export default api;
