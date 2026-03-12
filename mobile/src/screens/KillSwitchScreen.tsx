import React, { useCallback, useState } from 'react';
import { Alert, RefreshControl, ScrollView, StyleSheet, Text, View } from 'react-native';
import { useFocusEffect } from '@react-navigation/native';

import { ActionButton } from '../components/ActionButton';
import { MfaModal } from '../components/MfaModal';
import { ScreenContainer } from '../components/ScreenContainer';
import { SectionHeader } from '../components/SectionHeader';
import { StatusPill } from '../components/StatusPill';
import { useApi } from '../hooks/useApi';
import { colors } from '../theme/colors';
import { fontFamilies } from '../theme/typography';
import { formatDateTime } from '../utils/format';
import { isNetworkError } from '../services/http';
import { KillSwitchStatusResponse } from '../types/api';

export const KillSwitchScreen: React.FC = () => {
  const { fetchKillSwitchStatus, verifyMfa, activateKillSwitch, alpacaClient, cancelAllOrders, closeAllPositions, fetchPositions } = useApi();
  const [status, setStatus] = useState<KillSwitchStatusResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [modalVisible, setModalVisible] = useState(false);
  const [actionLoading, setActionLoading] = useState(false);

  const loadStatus = useCallback(async () => {
    setLoading(true);
    try {
      const data = await fetchKillSwitchStatus();
      setStatus(data);
    } catch {
      setStatus(null);
    } finally {
      setLoading(false);
    }
  }, [fetchKillSwitchStatus]);

  useFocusEffect(
    useCallback(() => {
      loadStatus();
    }, [loadStatus]),
  );

  const handleActivate = async (code: string) => {
    setActionLoading(true);
    try {
      const result = await verifyMfa(code);
      if (!result.verified) {
        Alert.alert('MFA failed', 'The code was not accepted.');
        return;
      }
      await activateKillSwitch({ reason: 'manual_activation_mobile', mfaCode: code });
      setModalVisible(false);
      await loadStatus();
    } catch (error) {
      if (alpacaClient && isNetworkError(error)) {
        Alert.alert(
          'Server unreachable',
          'Do you want to execute an emergency close via Alpaca instead?',
          [
            { text: 'Cancel', style: 'cancel' },
            {
              text: 'Emergency Close',
              style: 'destructive',
              onPress: async () => {
                await cancelAllOrders();
                const positions = await fetchPositions();
                await closeAllPositions(positions.data);
              },
            },
          ],
        );
      } else {
        Alert.alert('Activation failed', 'Unable to activate kill switch.');
      }
    } finally {
      setActionLoading(false);
    }
  };

  return (
    <ScreenContainer>
      <ScrollView
        refreshControl={<RefreshControl refreshing={loading} onRefresh={loadStatus} tintColor={colors.brand} />}
      >
        <SectionHeader
          title="Kill Switch"
          subtitle="Immediate emergency shutdown"
          rightElement={status ? <StatusPill status={status.active ? 'RED' : 'GREEN'} label={status.active ? 'Active' : 'Armed'} /> : null}
        />
        <View style={styles.panel}>
          <Text style={styles.panelText}>Triggered: {formatDateTime(status?.triggered_at)}</Text>
          <Text style={styles.panelText}>Reason: {status?.reason ?? '--'}</Text>
          <Text style={styles.panelText}>Safe Mode: {status?.safe_mode ? 'Yes' : 'No'}</Text>
        </View>
        <View style={styles.dangerBox}>
          <Text style={styles.dangerTitle}>Emergency Override</Text>
          <Text style={styles.dangerText}>
            Activating the kill switch cancels all orders, closes all positions, and disables trading.
          </Text>
          <ActionButton
            label="Activate Kill Switch"
            onPress={() => setModalVisible(true)}
            variant="danger"
          />
        </View>
      </ScrollView>
      <MfaModal
        visible={modalVisible}
        onClose={() => setModalVisible(false)}
        onConfirm={handleActivate}
        loading={actionLoading}
      />
    </ScreenContainer>
  );
};

const styles = StyleSheet.create({
  panel: {
    backgroundColor: colors.panel,
    borderRadius: 18,
    padding: 16,
    marginBottom: 18,
  },
  panelText: {
    color: colors.cloud,
    fontFamily: fontFamilies.medium,
    fontSize: 13,
    marginBottom: 4,
  },
  dangerBox: {
    borderRadius: 20,
    padding: 20,
    backgroundColor: 'rgba(214, 69, 80, 0.12)',
    borderWidth: 1,
    borderColor: 'rgba(214, 69, 80, 0.4)',
  },
  dangerTitle: {
    color: colors.snow,
    fontFamily: fontFamilies.semiBold,
    fontSize: 18,
    marginBottom: 8,
  },
  dangerText: {
    color: colors.cloud,
    fontFamily: fontFamilies.regular,
    fontSize: 13,
    marginBottom: 16,
  },
});
