import React from 'react';
import { Button } from './ui/button';
import { Badge } from './ui/badge';
import UserAvatar from './UserAvatar';
import { Coins, Trophy, Flame, User, Settings, LogOut, ShieldCheck } from 'lucide-react';
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from './ui/dropdown-menu';

const Header = ({ user, onLogout, onProfileClick, onSettingsClick, onDeveloperClick, canOpenDeveloper = false, rewardUnreadCount = 0 }) => {
  return (
    <header className="bg-gradient-to-r from-green-800 via-green-900 to-black text-white p-4 shadow-xl">
      <div className="container mx-auto flex items-center justify-between">
        <div className="flex items-center space-x-4">
          <div className="text-3xl font-bold bg-gradient-to-r from-green-400 to-green-300 bg-clip-text text-transparent">
            CRAMSPACE
          </div>
          <Badge variant="secondary" className="bg-green-500 text-black font-semibold">
            Learning Platform
          </Badge>
        </div>

        {user && (
          <div className="flex items-center space-x-6">
            {user.isGuest && (
              <Badge variant="secondary" className="bg-orange-500 text-black font-semibold">
                Guest Mode
              </Badge>
            )}
            <div className="flex items-center space-x-2 bg-black bg-opacity-50 rounded-lg px-3 py-1">
              <Coins className="h-5 w-5 text-green-400" />
              <span className="font-semibold text-white">{user.cramcoins?.toLocaleString()}</span>
            </div>

            <div className="flex items-center space-x-2 bg-black bg-opacity-50 rounded-lg px-3 py-1">
              <Trophy className="h-5 w-5 text-green-400" />
              <span className="font-semibold text-white">{user.level}</span>
            </div>

            <div className="flex items-center space-x-2 bg-black bg-opacity-50 rounded-lg px-3 py-1">
              <Flame className="h-5 w-5 text-green-400" />
              <span className="font-semibold text-white">{user.streak ?? 0}</span>
            </div>

            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button variant="ghost" className="relative h-10 w-10 rounded-full">
                  <UserAvatar className="h-10 w-10" name={user.inGameName || user.in_game_name} profilePictureUrl={user.profilePictureUrl || user.profile_picture_url} fallbackClassName="bg-gradient-to-br from-green-600 to-green-800 text-white font-semibold" />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent className="w-56" align="end" forceMount>
                <div className="flex flex-col space-y-1 p-2">
                  <p className="text-sm font-medium leading-none">{user.inGameName || user.in_game_name}</p>
                  <p className="text-xs leading-none text-muted-foreground">{user.email}</p>
                </div>
                <DropdownMenuSeparator />
                <DropdownMenuItem onClick={onProfileClick}>
                  <User className="mr-2 h-4 w-4" />
                  <span>Profile</span>
                </DropdownMenuItem>
                {canOpenDeveloper && onDeveloperClick && (
                  <DropdownMenuItem onClick={onDeveloperClick}>
                    <ShieldCheck className="mr-2 h-4 w-4" />
                    <span>Developer tools</span>
                  </DropdownMenuItem>
                )}
                <DropdownMenuItem onClick={onSettingsClick}>
                  <Settings className="mr-2 h-4 w-4" />
                  <span>Settings &amp; Messages</span>
                  {rewardUnreadCount > 0 && <span className="ml-auto rounded-full bg-emerald-500 px-2 py-0.5 text-xs font-bold text-slate-950">{rewardUnreadCount}</span>}
                </DropdownMenuItem>
                <DropdownMenuSeparator />
                <DropdownMenuItem onClick={onLogout}>
                  <LogOut className="mr-2 h-4 w-4" />
                  <span>Log out</span>
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </div>
        )}
      </div>
    </header>
  );
};

export default Header;
