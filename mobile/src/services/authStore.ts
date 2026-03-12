import { DEFAULTS, STORAGE_KEYS } from '../config/constants';
import { deleteItem, getItem, setItem } from './secureStore';

export type TokenBundle = {
  accessToken: string;
  refreshToken: string;
  accessExpiresAt: string;
  refreshExpiresAt: string;
};

export type ServerConfig = {
  serverUrl: string;
};

export type AlpacaConfig = {
  baseUrl: string;
  keyId: string;
  secretKey: string;
};

export async function saveTokens(tokens: TokenBundle): Promise<void> {
  await Promise.all([
    setItem(STORAGE_KEYS.accessToken, tokens.accessToken),
    setItem(STORAGE_KEYS.refreshToken, tokens.refreshToken),
    setItem(STORAGE_KEYS.accessExpiresAt, tokens.accessExpiresAt),
    setItem(STORAGE_KEYS.refreshExpiresAt, tokens.refreshExpiresAt),
  ]);
}

export async function getTokens(): Promise<TokenBundle | null> {
  const [accessToken, refreshToken, accessExpiresAt, refreshExpiresAt] = await Promise.all([
    getItem(STORAGE_KEYS.accessToken),
    getItem(STORAGE_KEYS.refreshToken),
    getItem(STORAGE_KEYS.accessExpiresAt),
    getItem(STORAGE_KEYS.refreshExpiresAt),
  ]);

  if (!accessToken || !refreshToken || !accessExpiresAt || !refreshExpiresAt) {
    return null;
  }

  return {
    accessToken,
    refreshToken,
    accessExpiresAt,
    refreshExpiresAt,
  };
}

export async function clearTokens(): Promise<void> {
  await Promise.all([
    deleteItem(STORAGE_KEYS.accessToken),
    deleteItem(STORAGE_KEYS.refreshToken),
    deleteItem(STORAGE_KEYS.accessExpiresAt),
    deleteItem(STORAGE_KEYS.refreshExpiresAt),
  ]);
}

export async function setBiometricEnabled(enabled: boolean): Promise<void> {
  await setItem(STORAGE_KEYS.biometricEnabled, enabled ? 'true' : 'false');
}

export async function getBiometricEnabled(): Promise<boolean> {
  const value = await getItem(STORAGE_KEYS.biometricEnabled);
  return value === 'true';
}

export async function setServerConfig(config: ServerConfig): Promise<void> {
  await setItem(STORAGE_KEYS.serverUrl, config.serverUrl);
}

export async function getServerConfig(): Promise<ServerConfig> {
  const serverUrl = (await getItem(STORAGE_KEYS.serverUrl)) ?? DEFAULTS.serverUrl;
  return { serverUrl };
}

export async function setAlpacaConfig(config: AlpacaConfig): Promise<void> {
  await Promise.all([
    setItem(STORAGE_KEYS.alpacaBaseUrl, config.baseUrl),
    setItem(STORAGE_KEYS.alpacaKeyId, config.keyId),
    setItem(STORAGE_KEYS.alpacaSecretKey, config.secretKey),
  ]);
}

export async function getAlpacaConfig(): Promise<AlpacaConfig | null> {
  const [baseUrl, keyId, secretKey] = await Promise.all([
    getItem(STORAGE_KEYS.alpacaBaseUrl),
    getItem(STORAGE_KEYS.alpacaKeyId),
    getItem(STORAGE_KEYS.alpacaSecretKey),
  ]);

  if (!keyId || !secretKey) {
    return null;
  }

  return {
    baseUrl: baseUrl ?? DEFAULTS.alpacaBaseUrl,
    keyId,
    secretKey,
  };
}
