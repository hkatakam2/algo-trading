import React, { useEffect, useState } from 'react';
import {
  Modal,
  Pressable,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';

import { colors } from '../theme/colors';
import { fontFamilies } from '../theme/typography';
import { ActionButton } from './ActionButton';

type MfaModalProps = {
  visible: boolean;
  onClose: () => void;
  onConfirm: (code: string) => void;
  loading?: boolean;
};

export const MfaModal: React.FC<MfaModalProps> = ({ visible, onClose, onConfirm, loading }) => {
  const [code, setCode] = useState('');

  useEffect(() => {
    if (!visible) {
      setCode('');
    }
  }, [visible]);

  const handleConfirm = () => {
    if (!code.trim()) {
      return;
    }
    onConfirm(code.trim());
    setCode('');
  };

  return (
    <Modal animationType="fade" transparent visible={visible}>
      <View style={styles.overlay}>
        <View style={styles.card}>
          <Text style={styles.title}>MFA Confirmation</Text>
          <Text style={styles.subtitle}>
            Enter your MFA code to continue. This action will immediately flatten positions.
          </Text>
          <TextInput
            style={styles.input}
            placeholder="123456"
            placeholderTextColor={colors.cloud}
            keyboardType="number-pad"
            value={code}
            onChangeText={setCode}
            maxLength={8}
          />
          <View style={styles.actions}>
            <Pressable onPress={onClose}>
              <Text style={styles.cancelText}>Cancel</Text>
            </Pressable>
            <ActionButton label="Confirm" onPress={handleConfirm} loading={loading} />
          </View>
        </View>
      </View>
    </Modal>
  );
};

const styles = StyleSheet.create({
  overlay: {
    flex: 1,
    backgroundColor: 'rgba(10, 12, 24, 0.75)',
    justifyContent: 'center',
    alignItems: 'center',
    padding: 24,
  },
  card: {
    width: '100%',
    backgroundColor: colors.panel,
    borderRadius: 20,
    padding: 20,
  },
  title: {
    color: colors.snow,
    fontFamily: fontFamilies.semiBold,
    fontSize: 20,
    marginBottom: 8,
  },
  subtitle: {
    color: colors.cloud,
    fontFamily: fontFamilies.regular,
    fontSize: 13,
    marginBottom: 14,
  },
  input: {
    borderWidth: 1,
    borderColor: colors.fog,
    borderRadius: 12,
    padding: 12,
    color: colors.snow,
    fontFamily: fontFamilies.semiBold,
    fontSize: 16,
    letterSpacing: 2,
    marginBottom: 16,
  },
  actions: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
  },
  cancelText: {
    color: colors.cloud,
    fontFamily: fontFamilies.medium,
  },
});
