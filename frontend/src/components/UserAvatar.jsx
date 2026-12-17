import React from 'react';
import { Avatar, AvatarFallback, AvatarImage } from './ui/avatar';
import { resolveProfilePictureUrl } from '../services/api';

export default function UserAvatar({ name, profilePictureUrl, className, fallbackClassName }) {
  const initials = (name || '??').trim().slice(0, 2).toUpperCase() || '??';
  const imageUrl = resolveProfilePictureUrl(profilePictureUrl);

  return (
    <Avatar className={className}>
      {imageUrl && <AvatarImage src={imageUrl} alt={`${name || 'User'} profile picture`} />}
      <AvatarFallback className={fallbackClassName}>{initials}</AvatarFallback>
    </Avatar>
  );
}
