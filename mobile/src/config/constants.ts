export const STORAGE_KEYS = {
  accessToken: 'auth.access_token',
  refreshToken: 'auth.refresh_token',
  accessExpiresAt: 'auth.access_expires_at',
  refreshExpiresAt: 'auth.refresh_expires_at',
  biometricEnabled: 'auth.biometric_enabled',
  serverUrl: 'config.server_url',
  alpacaKeyId: 'alpaca.key_id',
  alpacaSecretKey: 'alpaca.secret_key',
  alpacaBaseUrl: 'alpaca.base_url',
  fcmToken: 'notifications.fcm_token',
};

export const DEFAULTS = {
  serverUrl: 'http://10.0.2.2:8000',
  alpacaBaseUrl: 'https://paper-api.alpaca.markets',
};

export const REQUEST_TIMEOUT_MS = 15000;
