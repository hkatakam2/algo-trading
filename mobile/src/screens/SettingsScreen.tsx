import React, { useEffect, useState } from 'react';
import { ScrollView, StyleSheet, Switch, Text, TextInput, View } from 'react-native';

import { useAuth } from '../app/AuthProvider';
import { ActionButton } from '../components/ActionButton';
import { ScreenContainer } from '../components/ScreenContainer';
import { SectionHeader } from '../components/SectionHeader';
import { colors } from '../theme/colors';
import { fontFamilies } from '../theme/typography';

export const SettingsScreen: React.FC = () => {
  const {
    biometricEnabled,
    setBiometricEnabled,
    serverConfig,
    alpacaConfig,
    updateServerConfig,
    updateAlpacaConfig,
    signOut,
  } = useAuth();

  const [serverUrl, setServerUrl] = useState(serverConfig.serverUrl);
  const [alpacaBaseUrl, setAlpacaBaseUrl] = useState(alpacaConfig?.baseUrl ?? '');
  const [alpacaKeyId, setAlpacaKeyId] = useState(alpacaConfig?.keyId ?? '');
  const [alpacaSecretKey, setAlpacaSecretKey] = useState(alpacaConfig?.secretKey ?? '');

  useEffect(() => {
    setServerUrl(serverConfig.serverUrl);
  }, [serverConfig.serverUrl]);

  useEffect(() => {
    setAlpacaBaseUrl(alpacaConfig?.baseUrl ?? '');
    setAlpacaKeyId(alpacaConfig?.keyId ?? '');
    setAlpacaSecretKey(alpacaConfig?.secretKey ?? '');
  }, [alpacaConfig]);

  const handleSave = async () => {
    await updateServerConfig({ serverUrl: serverUrl.trim() });
    if (alpacaKeyId.trim() && alpacaSecretKey.trim()) {
      await updateAlpacaConfig({
        baseUrl: alpacaBaseUrl.trim() || 'https://paper-api.alpaca.markets',
        keyId: alpacaKeyId.trim(),
        secretKey: alpacaSecretKey.trim(),
      });
    }
  };

  return (
    <ScreenContainer>
      <ScrollView>
        <SectionHeader title="Settings" subtitle="Mobile controls & fallback" />
        <View style={styles.card}>
          <Text style={styles.sectionTitle}>Security</Text>
          <View style={styles.row}>
            <Text style={styles.rowLabel}>Biometric Unlock</Text>
            <Switch
              value={biometricEnabled}
              onValueChange={setBiometricEnabled}
              trackColor={{ true: colors.brand, false: colors.fog }}
              thumbColor={colors.snow}
            />
          </View>
        </View>
        <View style={styles.card}>
          <Text style={styles.sectionTitle}>API Server</Text>
          <Text style={styles.label}>Base URL</Text>
          <TextInput
            style={styles.input}
            placeholder="https://api.yourdomain.com"
            placeholderTextColor={colors.cloud}
            value={serverUrl}
            onChangeText={setServerUrl}
            autoCapitalize="none"
          />
        </View>
        <View style={styles.card}>
          <Text style={styles.sectionTitle}>Alpaca Fallback</Text>
          <Text style={styles.label}>Base URL</Text>
          <TextInput
            style={styles.input}
            placeholder="https://paper-api.alpaca.markets"
            placeholderTextColor={colors.cloud}
            value={alpacaBaseUrl}
            onChangeText={setAlpacaBaseUrl}
            autoCapitalize="none"
          />
          <Text style={styles.label}>Key ID</Text>
          <TextInput
            style={styles.input}
            placeholder="PK..."
            placeholderTextColor={colors.cloud}
            value={alpacaKeyId}
            onChangeText={setAlpacaKeyId}
            autoCapitalize="none"
          />
          <Text style={styles.label}>Secret Key</Text>
          <TextInput
            style={styles.input}
            placeholder="••••••••"
            placeholderTextColor={colors.cloud}
            value={alpacaSecretKey}
            onChangeText={setAlpacaSecretKey}
            autoCapitalize="none"
            secureTextEntry
          />
          <Text style={styles.helperText}>
            Use a dedicated Alpaca key with read + close permissions. Stored securely on device.
          </Text>
        </View>
        <ActionButton label="Save Settings" onPress={handleSave} />
        <View style={styles.signOut}>
          <ActionButton label="Sign Out" onPress={signOut} variant="ghost" />
        </View>
      </ScrollView>
    </ScreenContainer>
  );
};

const styles = StyleSheet.create({
  card: {
    backgroundColor: colors.panel,
    borderRadius: 18,
    padding: 16,
    marginBottom: 16,
  },
  sectionTitle: {
    color: colors.snow,
    fontFamily: fontFamilies.semiBold,
    fontSize: 16,
    marginBottom: 12,
  },
  label: {
    color: colors.cloud,
    fontFamily: fontFamilies.medium,
    fontSize: 11,
    textTransform: 'uppercase',
    letterSpacing: 0.6,
    marginBottom: 6,
  },
  input: {
    borderWidth: 1,
    borderColor: colors.fog,
    borderRadius: 12,
    padding: 10,
    color: colors.snow,
    fontFamily: fontFamilies.medium,
    marginBottom: 12,
  },
  row: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
  },
  rowLabel: {
    color: colors.snow,
    fontFamily: fontFamilies.medium,
    fontSize: 14,
  },
  helperText: {
    color: colors.cloud,
    fontFamily: fontFamilies.regular,
    fontSize: 12,
  },
  signOut: {
    marginTop: 16,
  },
});
