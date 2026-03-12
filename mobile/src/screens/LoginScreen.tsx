import React, { useEffect, useState } from 'react';
import {
  ActivityIndicator,
  KeyboardAvoidingView,
  Platform,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';

import { useAuth } from '../app/AuthProvider';
import { ActionButton } from '../components/ActionButton';
import { ScreenContainer } from '../components/ScreenContainer';
import { useApi } from '../hooks/useApi';
import { isBiometricAvailable, promptBiometric } from '../services/biometrics';
import { colors } from '../theme/colors';
import { fontFamilies } from '../theme/typography';

export const LoginScreen: React.FC = () => {
  const {
    session,
    isHydrating,
    biometricEnabled,
    isUnlocked,
    setUnlocked,
    signIn,
    serverConfig,
    updateServerConfig,
  } = useAuth();
  const { login } = useApi();
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [serverUrl, setServerUrl] = useState(serverConfig.serverUrl);
  const [isBusy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [biometricReady, setBiometricReady] = useState(false);

  useEffect(() => {
    isBiometricAvailable().then(setBiometricReady).catch(() => setBiometricReady(false));
  }, []);

  useEffect(() => {
    setServerUrl(serverConfig.serverUrl);
  }, [serverConfig.serverUrl]);

  const handleUnlock = async () => {
    setError('');
    const success = await promptBiometric('Unlock Algo Trading');
    if (success) {
      setUnlocked(true);
    } else {
      setError('Biometric unlock failed.');
    }
  };

  const handleLogin = async () => {
    setError('');
    setBusy(true);
    try {
      const trimmedUrl = serverUrl.trim();
      if (!trimmedUrl) {
        setError('Server URL is required.');
        return;
      }
      await updateServerConfig({ serverUrl: trimmedUrl });
      const tokens = await login(username.trim(), password);
      await signIn({
        accessToken: tokens.access_token,
        refreshToken: tokens.refresh_token,
        accessExpiresAt: tokens.access_expires_at,
        refreshExpiresAt: tokens.refresh_expires_at,
      });
    } catch (err) {
      setError('Login failed. Check your credentials and server URL.');
    } finally {
      setBusy(false);
    }
  };

  if (isHydrating) {
    return (
      <ScreenContainer>
        <View style={styles.center}>
          <ActivityIndicator color={colors.brand} />
        </View>
      </ScreenContainer>
    );
  }

  if (session && biometricEnabled && !isUnlocked) {
    return (
      <ScreenContainer>
        <View style={styles.center}>
          <Text style={styles.title}>Welcome back</Text>
          <Text style={styles.subtitle}>Confirm biometrics to continue.</Text>
          <ActionButton
            label={biometricReady ? 'Unlock with Biometrics' : 'Biometrics Unavailable'}
            onPress={handleUnlock}
            disabled={!biometricReady}
            style={{ width: '100%' }}
          />
          {error ? <Text style={styles.error}>{error}</Text> : null}
        </View>
      </ScreenContainer>
    );
  }

  return (
    <ScreenContainer>
      <KeyboardAvoidingView
        style={{ flex: 1 }}
        behavior={Platform.OS === 'ios' ? 'padding' : undefined}
      >
        <View style={styles.header}>
          <Text style={styles.title}>Algo Trading</Text>
          <Text style={styles.subtitle}>Secure command center for your live system.</Text>
        </View>
        <View style={styles.card}>
          <Text style={styles.label}>Server URL</Text>
          <TextInput
            style={styles.input}
            placeholder=\"https://api.yourdomain.com\"
            placeholderTextColor={colors.cloud}
            value={serverUrl}
            onChangeText={setServerUrl}
            autoCapitalize=\"none\"
          />
          <Text style={styles.label}>Username</Text>
          <TextInput
            style={styles.input}
            placeholder="admin"
            placeholderTextColor={colors.cloud}
            value={username}
            onChangeText={setUsername}
            autoCapitalize="none"
          />
          <Text style={styles.label}>Password</Text>
          <TextInput
            style={styles.input}
            placeholder="••••••••"
            placeholderTextColor={colors.cloud}
            value={password}
            onChangeText={setPassword}
            secureTextEntry
          />
          {error ? <Text style={styles.error}>{error}</Text> : null}
          <ActionButton label="Sign In" onPress={handleLogin} loading={isBusy} />
        </View>
      </KeyboardAvoidingView>
    </ScreenContainer>
  );
};

const styles = StyleSheet.create({
  center: {
    flex: 1,
    justifyContent: 'center',
    gap: 16,
  },
  header: {
    marginTop: 40,
    marginBottom: 24,
  },
  title: {
    fontFamily: fontFamilies.semiBold,
    fontSize: 28,
    color: colors.snow,
  },
  subtitle: {
    fontFamily: fontFamilies.regular,
    fontSize: 14,
    color: colors.cloud,
    marginTop: 8,
  },
  card: {
    backgroundColor: colors.panel,
    borderRadius: 20,
    padding: 20,
    gap: 12,
  },
  label: {
    fontFamily: fontFamilies.medium,
    fontSize: 12,
    textTransform: 'uppercase',
    letterSpacing: 0.7,
    color: colors.cloud,
  },
  input: {
    borderWidth: 1,
    borderColor: colors.fog,
    borderRadius: 12,
    padding: 12,
    color: colors.snow,
    fontFamily: fontFamilies.medium,
  },
  error: {
    color: colors.danger,
    fontFamily: fontFamilies.medium,
  },
});
