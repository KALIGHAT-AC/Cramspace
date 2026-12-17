import React, { useCallback, useEffect, useState } from 'react';
import { Button } from './ui/button';
import { Input } from './ui/input';
import { Label } from './ui/label';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from './ui/card';
import { Tabs, TabsContent, TabsList, TabsTrigger } from './ui/tabs';
import { Alert, AlertDescription } from './ui/alert';
import { Mail, Lock, User, Eye, EyeOff } from 'lucide-react';

const readPendingRegistrationId = () => {
  try { return window.sessionStorage.getItem('cramspace_pending_registration'); } catch { return null; }
};
const storePendingRegistrationId = (value) => {
  try {
    if (value) window.sessionStorage.setItem('cramspace_pending_registration', value);
    else window.sessionStorage.removeItem('cramspace_pending_registration');
  } catch { /* OTP flow remains usable in this tab without persistence. */ }
};

const AuthForm = ({ onLogin, onSignup, onVerifyRegistration, onResendRegistrationOtp, onRecoverRegistration, onGuestMode }) => {
  const [isLogin, setIsLogin] = useState(true);
  const [showPassword, setShowPassword] = useState(false);
  const [formData, setFormData] = useState({
    email: '',
    password: '',
    inGameName: '',
    confirmPassword: ''
  });
  const [errors, setErrors] = useState({});
  const [isLoading, setIsLoading] = useState(false);
  const [pendingRegistration, setPendingRegistration] = useState(null);
  const [otp, setOtp] = useState('');
  const [secondsLeft, setSecondsLeft] = useState(0);
  const [resendSeconds, setResendSeconds] = useState(0);

  const applyRegistrationState = useCallback((result) => {
    if (!result || result.state === 'unavailable' || result.state === 'expired') {
      storePendingRegistrationId(null);
      setPendingRegistration(null);
      setErrors({ submit: 'This registration session is unavailable or has expired. You can sign in or start again.' });
      return;
    }
    if (result.state === 'completed') {
      storePendingRegistrationId(null);
      setPendingRegistration(null);
      setIsLogin(true);
      setErrors({ submit: 'This registration is already complete. Sign in to continue.' });
      return;
    }
    setPendingRegistration(result);
    setSecondsLeft(Math.max(0, Math.ceil((Date.parse(result.otp_expires_at) - Date.now()) / 1000)) || result.expires_in_seconds || 0);
    setResendSeconds(Math.max(0, Math.ceil((Date.parse(result.resend_available_at) - Date.now()) / 1000)) || result.resend_after_seconds || 0);
    setErrors({});
  }, []);

  useEffect(() => {
    const registrationId = readPendingRegistrationId();
    if (!registrationId || !onRecoverRegistration) return;
    let active = true;
    onRecoverRegistration(registrationId).then(result => {
      if (active) applyRegistrationState(result);
    }).catch(() => {
      if (active) setErrors({ submit: 'Could not check the pending registration. Retry by refreshing or return to login.' });
    });
    return () => { active = false; };
  }, [onRecoverRegistration, applyRegistrationState]);

  useEffect(() => {
    if (!pendingRegistration) return undefined;
    const timer = window.setInterval(() => {
      setSecondsLeft(Math.max(0, Math.ceil((Date.parse(pendingRegistration.otp_expires_at) - Date.now()) / 1000)));
      setResendSeconds(Math.max(0, Math.ceil((Date.parse(pendingRegistration.resend_available_at) - Date.now()) / 1000)));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [pendingRegistration]);

  const handleInputChange = (e) => {
    const { name, value } = e.target;
    setFormData(prev => ({
      ...prev,
      [name]: value
    }));
    if (errors[name]) {
      setErrors(prev => ({
        ...prev,
        [name]: ''
      }));
    }
  };

  const validateForm = () => {
    const newErrors = {};

    if (!formData.email) {
      newErrors.email = 'Email is required';
    } else if (!/\S+@\S+\.\S+/.test(formData.email)) {
      newErrors.email = 'Email is invalid';
    }

    if (!formData.password) {
      newErrors.password = 'Password is required';
    } else if (formData.password.length < 6) {
      newErrors.password = 'Password must be at least 6 characters';
    }

    if (!isLogin) {
      if (!formData.inGameName) {
        newErrors.inGameName = 'In Game Name is required';
      } else if (formData.inGameName.length < 3) {
        newErrors.inGameName = 'In Game Name must be at least 3 characters';
      }

      if (!formData.confirmPassword) {
        newErrors.confirmPassword = 'Please confirm your password';
      } else if (formData.password !== formData.confirmPassword) {
        newErrors.confirmPassword = 'Passwords do not match';
      }
    }

    setErrors(newErrors);
    return Object.keys(newErrors).length === 0;
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (!validateForm()) return;

    setIsLoading(true);
    try {
      if (isLogin) {
        await onLogin(formData.email, formData.password);
      } else {
        const result = await onSignup(formData.email, formData.password, formData.inGameName);
        if (result.expires_in_seconds > 0) storePendingRegistrationId(result.registration_id);
        applyRegistrationState({ ...result, state: result.expires_in_seconds > 0 ? 'pending' : 'unavailable' });
        setSecondsLeft(Math.max(0, Math.ceil((Date.parse(result.otp_expires_at) - Date.now()) / 1000)) || result.expires_in_seconds || 0);
        setResendSeconds(Math.max(0, Math.ceil((Date.parse(result.resend_available_at) - Date.now()) / 1000)) || result.resend_after_seconds || 0);
        setOtp('');
        setErrors({});
      }
    } catch (error) {
      setErrors({ submit: error.message });
    } finally {
      setIsLoading(false);
    }
  };

  const handleVerifyOtp = async (event) => {
    event.preventDefault();
    if (!pendingRegistration || otp.length !== 6 || isLoading) return;
    setIsLoading(true);
    try {
      await onVerifyRegistration(pendingRegistration.registration_id, otp);
      storePendingRegistrationId(null);
    } catch (error) {
      setErrors({ submit: error.message || 'The verification code could not be checked.' });
    } finally {
      setIsLoading(false);
    }
  };

  const handleResendOtp = async () => {
    if (!pendingRegistration || resendSeconds > 0 || isLoading) return;
    setIsLoading(true);
    setErrors({});
    try {
      const result = await onResendRegistrationOtp(pendingRegistration.registration_id);
      applyRegistrationState({ ...result, state: 'pending' });
      setSecondsLeft(Math.max(0, Math.ceil((Date.parse(result.otp_expires_at) - Date.now()) / 1000)) || result.expires_in_seconds || 0);
      setResendSeconds(Math.max(0, Math.ceil((Date.parse(result.resend_available_at) - Date.now()) / 1000)) || result.resend_after_seconds || 0);
      setOtp('');
    } catch (error) {
      setErrors({ submit: error.message || 'A new code could not be sent.' });
    } finally {
      setIsLoading(false);
    }
  };

  const formatCountdown = (seconds) => `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;

  return (
    <div className="min-h-screen bg-gradient-to-br from-green-900 via-black to-green-800 flex items-center justify-center p-4">
      <div className="w-full max-w-md">
        <Card className="backdrop-blur-sm bg-black/40 border-green-500/30 shadow-2xl">
          <CardHeader className="text-center">
            <CardTitle className="text-3xl font-bold bg-gradient-to-r from-green-400 to-green-300 bg-clip-text text-transparent">
              CRAMSPACE
            </CardTitle>
            <CardDescription className="text-white">
              {pendingRegistration ? 'Verify your email to finish creating your account' : (isLogin ? 'Welcome back! Sign in to continue learning' : 'Join the ultimate learning adventure')}
            </CardDescription>
          </CardHeader>
          <CardContent>
            {pendingRegistration ? (
              <form onSubmit={handleVerifyOtp} className="space-y-4">
                <p className="text-sm text-white/80">If this registration is eligible, a six-digit code was sent to <strong>{pendingRegistration.email_hint}</strong>. Code expires in {formatCountdown(secondsLeft)}.</p>
                {errors.submit && <Alert variant="destructive"><AlertDescription>{errors.submit}</AlertDescription></Alert>}
                <div className="space-y-2">
                  <Label htmlFor="registration-otp" className="text-white">Verification code</Label>
                  <Input id="registration-otp" inputMode="numeric" autoComplete="one-time-code" maxLength={6} value={otp}
                    onChange={(event) => setOtp(event.target.value.replace(/\D/g, '').slice(0, 6))}
                    onPaste={(event) => { const pasted = event.clipboardData.getData('text').replace(/\D/g, '').slice(0, 6); if (pasted) { event.preventDefault(); setOtp(pasted); } }}
                    className="bg-black/30 border-green-500/30 text-center text-xl tracking-[0.5em] text-white" />
                </div>
                <Button type="submit" disabled={isLoading || otp.length !== 6 || secondsLeft === 0} className="w-full bg-green-500 text-black">{isLoading ? 'Verifying…' : 'Verify email'}</Button>
                <Button type="button" variant="outline" disabled={isLoading || resendSeconds > 0} onClick={handleResendOtp} className="w-full border-green-500/50 text-white">
                  {resendSeconds > 0 ? `Resend code in ${formatCountdown(resendSeconds)}` : 'Resend code'}
                </Button>
                <Button type="button" variant="ghost" className="w-full text-white" onClick={() => { storePendingRegistrationId(null); setPendingRegistration(null); setOtp(''); setFormData(value => ({ ...value, password: '', confirmPassword: '' })); setErrors({}); setIsLogin(true); }}>Return to login</Button>
              </form>
            ) : <Tabs value={isLogin ? "login" : "signup"} onValueChange={(value) => { setIsLogin(value === "login"); setErrors({}); }}>
              <TabsList className="grid w-full grid-cols-2 mb-6">
                <TabsTrigger value="login">Login</TabsTrigger>
                <TabsTrigger value="signup">Sign Up</TabsTrigger>
              </TabsList>
              
              <form onSubmit={handleSubmit} className="space-y-4">
                {errors.submit && (
                  <Alert variant="destructive">
                    <AlertDescription>{errors.submit}</AlertDescription>
                  </Alert>
                )}

                <TabsContent value="login" className="space-y-4">
                  <div className="space-y-2">
                    <Label htmlFor="email" className="text-white">Email</Label>
                    <div className="relative">
                      <Mail className="absolute left-3 top-3 h-4 w-4 text-gray-400" />
                      <Input
                        id="email"
                        name="email"
                        type="email"
                        placeholder="Enter your email"
                        value={formData.email}
                        onChange={handleInputChange}
                        className="pl-10 bg-black/30 border-green-500/30 text-white placeholder:text-gray-300"
                      />
                    </div>
                    {errors.email && <p className="text-red-400 text-sm">{errors.email}</p>}
                  </div>

                  <div className="space-y-2">
                    <Label htmlFor="password" className="text-white">Password</Label>
                    <div className="relative">
                      <Lock className="absolute left-3 top-3 h-4 w-4 text-gray-400" />
                      <Input
                        id="password"
                        name="password"
                        type={showPassword ? "text" : "password"}
                        placeholder="Enter your password"
                        value={formData.password}
                        onChange={handleInputChange}
                        className="pl-10 pr-10 bg-black/30 border-green-500/30 text-white placeholder:text-gray-300"
                      />
                      <button
                        type="button"
                        onClick={() => setShowPassword(!showPassword)}
                        className="absolute right-3 top-3 text-gray-400 hover:text-white"
                      >
                        {showPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                      </button>
                    </div>
                    {errors.password && <p className="text-red-400 text-sm">{errors.password}</p>}
                  </div>
                </TabsContent>

                <TabsContent value="signup" className="space-y-4">
                  <div className="space-y-2">
                    <Label htmlFor="inGameName" className="text-white">In Game Name</Label>
                    <div className="relative">
                      <User className="absolute left-3 top-3 h-4 w-4 text-gray-400" />
                      <Input
                        id="inGameName"
                        name="inGameName"
                        type="text"
                        placeholder="Choose your unique username"
                        value={formData.inGameName}
                        onChange={handleInputChange}
                        className="pl-10 bg-black/30 border-green-500/30 text-white placeholder:text-gray-300"
                      />
                    </div>
                    {errors.inGameName && <p className="text-red-400 text-sm">{errors.inGameName}</p>}
                  </div>

                  <div className="space-y-2">
                    <Label htmlFor="email" className="text-white">Email</Label>
                    <div className="relative">
                      <Mail className="absolute left-3 top-3 h-4 w-4 text-gray-400" />
                      <Input
                        id="email"
                        name="email"
                        type="email"
                        placeholder="Enter your email"
                        value={formData.email}
                        onChange={handleInputChange}
                        className="pl-10 bg-black/30 border-green-500/30 text-white placeholder:text-gray-300"
                      />
                    </div>
                    {errors.email && <p className="text-red-400 text-sm">{errors.email}</p>}
                  </div>

                  <div className="space-y-2">
                    <Label htmlFor="password" className="text-white">Password</Label>
                    <div className="relative">
                      <Lock className="absolute left-3 top-3 h-4 w-4 text-gray-400" />
                      <Input
                        id="password"
                        name="password"
                        type={showPassword ? "text" : "password"}
                        placeholder="Create a password"
                        value={formData.password}
                        onChange={handleInputChange}
                        className="pl-10 pr-10 bg-black/30 border-green-500/30 text-white placeholder:text-gray-300"
                      />
                      <button
                        type="button"
                        onClick={() => setShowPassword(!showPassword)}
                        className="absolute right-3 top-3 text-gray-400 hover:text-white"
                      >
                        {showPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                      </button>
                    </div>
                    {errors.password && <p className="text-red-400 text-sm">{errors.password}</p>}
                  </div>

                  <div className="space-y-2">
                    <Label htmlFor="confirmPassword" className="text-white">Confirm Password</Label>
                    <div className="relative">
                      <Lock className="absolute left-3 top-3 h-4 w-4 text-gray-400" />
                      <Input
                        id="confirmPassword"
                        name="confirmPassword"
                        type="password"
                        placeholder="Confirm your password"
                        value={formData.confirmPassword}
                        onChange={handleInputChange}
                        className="pl-10 bg-black/30 border-green-500/30 text-white placeholder:text-gray-300"
                      />
                    </div>
                    {errors.confirmPassword && <p className="text-red-400 text-sm">{errors.confirmPassword}</p>}
                  </div>
                </TabsContent>

                <Button
                  type="submit"
                  className="w-full bg-gradient-to-r from-green-500 to-green-600 hover:from-green-600 hover:to-green-700 text-black font-semibold py-2 px-4 rounded-lg transition-all duration-200 transform hover:scale-105"
                  disabled={isLoading}
                >
                  {isLoading ? 'Please wait...' : (isLogin ? 'Sign In' : 'Create Account')}
                </Button>
              </form>
            </Tabs>}
            
            <div className="mt-6 pt-6 border-t border-green-500/30">
              <div className="text-center">
                <p className="text-white/80 text-sm mb-4">
                  Don't want to create an account? Try our platform first!
                </p>
                <Button
                  onClick={onGuestMode}
                  variant="outline"
                  className="w-full border-green-500/50 hover:bg-green-800/30 text-white font-semibold py-2 px-4 rounded-lg transition-all duration-200"
                >
                  <User className="h-4 w-4 mr-2" />
                  Continue as Guest
                </Button>
                <p className="text-white/60 text-xs mt-2">
                  Note: Guest progress won't be saved permanently
                </p>
              </div>
            </div>
          </CardContent>
        </Card>
      </div>
    </div>
  );
};

export default AuthForm;
