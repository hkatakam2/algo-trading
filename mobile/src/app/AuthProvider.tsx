import React, { createContext, useCallback, useContext, useMemo, useState } from 'react';

import {
  AlpacaConfig,
  ServerConfig,
  TokenBundle,
  clearTokens,
  getAlpacaConfig,
  getBiometricEnabled,
  getServerConfig,
  getTokens,
  saveTokens,
  setAlpacaConfig,
  setBiometricEnabled as setBiometricEnabledStore,
  setServerConfig,
} from '../services/authStore';
import { registerForPushNotificationsAsync, ensureAndroidChannel } from '../services/notifications';
import { DEFAULTS, STORAGE_KEYS } from '../config/constants';
import { setItem } from '../services/secureStore';

export type AuthContextValue = {
  session: TokenBundle | null;
  isHydrating: boolean;
  biometricEnabled: boolean;
  isUnlocked: boolean;
  serverConfig: ServerConfig;
  alpacaConfig: AlpacaConfig | null;
  signIn: (tokens: TokenBundle) => Promise<void>;
  updateTokens: (tokens: TokenBundle) => Promise<void>;
  signOut: () => Promise<void>;
  setBiometricEnabled: (enabled: boolean) => Promise<void>;
  setUnlocked: (unlocked: boolean) => void;
  updateServerConfig: (config: ServerConfig) => Promise<void>;
  updateAlpacaConfig: (config: AlpacaConfig) => Promise<void>;
  refreshConfig: () => Promise<void>;
};

const AuthContext = createContext<AuthContextValue | undefined>(undefined);

export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [session, setSession] = useState<TokenBundle | null>(null);
  const [isHydrating, setHydrating] = useState(true);
  const [biometricEnabled, setBiometricEnabled] = useState(false);
  const [isUnlocked, setUnlocked] = useState(false);
  const [serverConfig, setServerConfigState] = useState<ServerConfig>({
    serverUrl: DEFAULTS.serverUrl,
  });
  const [alpacaConfig, setAlpacaConfigState] = useState<AlpacaConfig | null>(null);

  const refreshConfig = useCallback(async () => {
    const [storedSession, storedBiometric, storedServer, storedAlpaca] = await Promise.all([
      getTokens(),
      getBiometricEnabled(),
      getServerConfig(),
      getAlpacaConfig(),
    ]);
    setSession(storedSession);
    setBiometricEnabled(storedBiometric);
    setServerConfigState(storedServer);
    setAlpacaConfigState(storedAlpaca);
    setUnlocked(!storedBiometric || !storedSession);
    setHydrating(false);
  }, []);

  React.useEffect(() => {
    refreshConfig();
  }, [refreshConfig]);

  const signIn = useCallback(async (tokens: TokenBundle) => {
    await saveTokens(tokens);
    setSession(tokens);
    setUnlocked(true);

    await ensureAndroidChannel();
    const fcmToken = await registerForPushNotificationsAsync();
    if (fcmToken) {
      await setItem(STORAGE_KEYS.fcmToken, fcmToken);
    }
  }, []);

  const updateTokens = useCallback(async (tokens: TokenBundle) => {
    await saveTokens(tokens);
    setSession(tokens);
  }, []);

  const signOut = useCallback(async () => {
    await clearTokens();
    setSession(null);
    setUnlocked(false);
  }, []);

  const handleBiometricToggle = useCallback(async (enabled: boolean) => {
    await setBiometricEnabledStore(enabled);
    setBiometricEnabled(enabled);
    if (!enabled) {
      setUnlocked(true);
    }
  }, []);

  const handleServerConfig = useCallback(async (config: ServerConfig) => {
    await setServerConfig(config);
    setServerConfigState(config);
  }, []);

  const handleAlpacaConfig = useCallback(async (config: AlpacaConfig) => {
    await setAlpacaConfig(config);
    setAlpacaConfigState(config);
  }, []);

  const value = useMemo<AuthContextValue>(
    () => ({
      session,
      isHydrating,
      biometricEnabled,
      isUnlocked,
      serverConfig,
      alpacaConfig,
      signIn,
      updateTokens,
      signOut,
      setBiometricEnabled: handleBiometricToggle,
      setUnlocked,
      updateServerConfig: handleServerConfig,
      updateAlpacaConfig: handleAlpacaConfig,
      refreshConfig,
    }),
    [
      session,
      isHydrating,
      biometricEnabled,
      isUnlocked,
      serverConfig,
      alpacaConfig,
      signIn,
      updateTokens,
      signOut,
      handleBiometricToggle,
      handleServerConfig,
      handleAlpacaConfig,
      refreshConfig,
    ],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
};

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error('useAuth must be used within AuthProvider');
  }
  return ctx;
}
