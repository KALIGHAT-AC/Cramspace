import React, { useState } from 'react';
import { Card, CardContent, CardHeader, CardTitle } from './ui/card';
import { Button } from './ui/button';
import { Input } from './ui/input';
import { Label } from './ui/label';
import { Textarea } from './ui/textarea';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from './ui/select';
import { Alert, AlertDescription } from './ui/alert';
import { ArrowLeft, Send, MessageSquare, CheckCircle } from 'lucide-react';

const ContactForm = ({ onBack, userInGameName }) => {
  const [formData, setFormData] = useState({
    inGameName: userInGameName || '',
    category: '',
    subject: '',
    message: '',
    priority: 'medium'
  });
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [submitted, setSubmitted] = useState(false);
  const [errors, setErrors] = useState({});

  const FORMSPREE_ENDPOINT = 'https://formspree.io/f/xlgajbzn';

  const handleInputChange = (name, value) => {
    setFormData(prev => ({ ...prev, [name]: value }));
    if (errors[name]) {
      setErrors(prev => ({ ...prev, [name]: '' }));
    }
  };

  const validateForm = () => {
    const newErrors = {};
    if (!formData.inGameName.trim()) newErrors.inGameName = 'In Game Name is required';
    if (!formData.category) newErrors.category = 'Please select a category';
    if (!formData.subject.trim()) newErrors.subject = 'Subject is required';
    if (!formData.message.trim()) {
      newErrors.message = 'Message is required';
    } else if (formData.message.trim().length < 10) {
      newErrors.message = 'Message must be at least 10 characters long';
    }
    setErrors(newErrors);
    return Object.keys(newErrors).length === 0;
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (!validateForm()) return;

    setIsSubmitting(true);
    try {
      const formDataForSubmission = new FormData();
      formDataForSubmission.append('inGameName', formData.inGameName);
      formDataForSubmission.append('category', formData.category);
      formDataForSubmission.append('subject', formData.subject);
      formDataForSubmission.append('message', formData.message);
      formDataForSubmission.append('priority', formData.priority);
      formDataForSubmission.append('_subject', `Cramspace Contact: ${formData.subject}`);

      const response = await fetch(FORMSPREE_ENDPOINT, {
        method: 'POST',
        body: formDataForSubmission,
        headers: { 'Accept': 'application/json' }
      });

      if (response.ok) {
        setSubmitted(true);
        setFormData({ inGameName: userInGameName || '', category: '', subject: '', message: '', priority: 'medium' });
      } else {
        throw new Error('Failed to send message');
      }
    } catch (error) {
      setErrors({ submit: 'Failed to send message. Please try again later.' });
    } finally {
      setIsSubmitting(false);
    }
  };

  if (submitted) {
    return (
      <div className="min-h-screen bg-gradient-to-br from-green-900 via-black to-green-800 text-white flex items-center justify-center p-4">
        <Card className="bg-black/60 backdrop-blur-sm border-green-500/30 max-w-md w-full" data-testid="contact-success-card">
          <CardContent className="p-8 text-center">
            <CheckCircle className="h-16 w-16 mx-auto mb-4 text-green-400" />
            <h2 className="text-2xl font-bold mb-2 text-white">Message Sent!</h2>
            <p className="text-white/80 mb-6">
              Thank you for contacting us. We'll get back to you soon using your In Game Name as reference.
            </p>
            <Button
              onClick={onBack}
              className="bg-gradient-to-r from-green-500 to-green-600 hover:from-green-600 hover:to-green-700 text-black font-semibold"
              data-testid="contact-return-btn"
            >
              Return to Profile
            </Button>
          </CardContent>
        </Card>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-gradient-to-br from-green-900 via-black to-green-800 text-white">
      <div className="container mx-auto p-6">
        <div className="flex items-center justify-between mb-8">
          <Button
            variant="ghost"
            onClick={onBack}
            className="text-white hover:bg-green-800/30"
            data-testid="contact-back-btn"
          >
            <ArrowLeft className="h-4 w-4 mr-2" />
            Back to Profile
          </Button>
          <h1 className="text-3xl font-bold text-green-400">
            Contact Game Owners
          </h1>
          <div className="w-24"></div>
        </div>

        <Card className="bg-black/40 backdrop-blur-sm border-green-500/30 max-w-2xl mx-auto">
          <CardHeader>
            <CardTitle className="flex items-center space-x-2 text-white">
              <MessageSquare className="h-5 w-5 text-green-400" />
              <span>Send us your feedback, suggestions, or report issues</span>
            </CardTitle>
          </CardHeader>
          <CardContent>
            <form onSubmit={handleSubmit} className="space-y-6" data-testid="contact-form">
              {errors.submit && (
                <Alert variant="destructive">
                  <AlertDescription>{errors.submit}</AlertDescription>
                </Alert>
              )}

              <div className="space-y-2">
                <Label htmlFor="inGameName" className="text-white">Your In Game Name</Label>
                <Input
                  id="inGameName"
                  data-testid="contact-ign-input"
                  value={formData.inGameName}
                  onChange={(e) => handleInputChange('inGameName', e.target.value)}
                  placeholder="Enter your In Game Name"
                  className="bg-black/30 border-green-500/30 text-white placeholder:text-gray-500"
                  disabled={!!userInGameName}
                />
                {errors.inGameName && <p className="text-red-400 text-sm">{errors.inGameName}</p>}
              </div>

              <div className="space-y-2">
                <Label htmlFor="category" className="text-white">Category</Label>
                <Select value={formData.category} onValueChange={(value) => handleInputChange('category', value)}>
                  <SelectTrigger className="bg-black/30 border-green-500/30 text-white" data-testid="contact-category-select">
                    <SelectValue placeholder="Select a category" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="bug-report">Bug Report</SelectItem>
                    <SelectItem value="feature-request">Feature Request</SelectItem>
                    <SelectItem value="feedback">General Feedback</SelectItem>
                    <SelectItem value="question-issue">Question/Content Issue</SelectItem>
                    <SelectItem value="account-issue">Account Issue</SelectItem>
                    <SelectItem value="suggestion">Suggestion</SelectItem>
                    <SelectItem value="other">Other</SelectItem>
                  </SelectContent>
                </Select>
                {errors.category && <p className="text-red-400 text-sm">{errors.category}</p>}
              </div>

              <div className="space-y-2">
                <Label htmlFor="priority" className="text-white">Priority</Label>
                <Select value={formData.priority} onValueChange={(value) => handleInputChange('priority', value)}>
                  <SelectTrigger className="bg-black/30 border-green-500/30 text-white" data-testid="contact-priority-select">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="low">Low</SelectItem>
                    <SelectItem value="medium">Medium</SelectItem>
                    <SelectItem value="high">High</SelectItem>
                    <SelectItem value="urgent">Urgent</SelectItem>
                  </SelectContent>
                </Select>
              </div>

              <div className="space-y-2">
                <Label htmlFor="subject" className="text-white">Subject</Label>
                <Input
                  id="subject"
                  data-testid="contact-subject-input"
                  value={formData.subject}
                  onChange={(e) => handleInputChange('subject', e.target.value)}
                  placeholder="Brief description of your message"
                  className="bg-black/30 border-green-500/30 text-white placeholder:text-gray-500"
                />
                {errors.subject && <p className="text-red-400 text-sm">{errors.subject}</p>}
              </div>

              <div className="space-y-2">
                <Label htmlFor="message" className="text-white">Message</Label>
                <Textarea
                  id="message"
                  data-testid="contact-message-input"
                  value={formData.message}
                  onChange={(e) => handleInputChange('message', e.target.value)}
                  placeholder="Please provide detailed information..."
                  rows={6}
                  className="bg-black/30 border-green-500/30 text-white placeholder:text-gray-500 resize-none"
                />
                {errors.message && <p className="text-red-400 text-sm">{errors.message}</p>}
                <p className="text-xs text-white/50">Minimum 10 characters required</p>
              </div>

              <Button
                type="submit"
                disabled={isSubmitting}
                data-testid="contact-submit-btn"
                className="w-full bg-gradient-to-r from-green-500 to-green-600 hover:from-green-600 hover:to-green-700 text-black font-semibold py-3"
              >
                {isSubmitting ? 'Sending...' : (
                  <>
                    <Send className="h-4 w-4 mr-2" />
                    Send Message
                  </>
                )}
              </Button>
            </form>

            <div className="mt-6 p-4 bg-green-900/20 rounded-lg border border-green-500/20">
              <h4 className="font-semibold text-green-400 mb-2">Need help? Here are some tips:</h4>
              <ul className="text-sm text-white/70 space-y-1">
                <li>- Be specific about any issues you're experiencing</li>
                <li>- Include your device/browser information if reporting bugs</li>
                <li>- For question issues, mention the subject and chapter</li>
                <li>- We'll respond using your In Game Name for privacy</li>
              </ul>
            </div>
          </CardContent>
        </Card>
      </div>
    </div>
  );
};

export default ContactForm;
