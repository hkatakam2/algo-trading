import React, { useCallback, useState } from 'react';
import { RefreshControl, ScrollView, StyleSheet, Text, View } from 'react-native';
import { useFocusEffect } from '@react-navigation/native';

import { MetricCard } from '../components/MetricCard';
import { ScreenContainer } from '../components/ScreenContainer';
import { SectionHeader } from '../components/SectionHeader';
import { StatusPill } from '../components/StatusPill';
import { useApi } from '../hooks/useApi';
import { colors } from '../theme/colors';
import { fontFamilies } from '../theme/typography';
import { formatCurrency, formatDateTime } from '../utils/format';
import { AccountResponse, SystemStatusResponse } from '../types/api';

export const DashboardScreen: React.FC = () => {
  const { fetchAccount, fetchSystemStatus } = useApi();
  const [account, setAccount] = useState<AccountResponse | null>(null);
  const [status, setStatus] = useState<SystemStatusResponse | null>(null);
  const [source, setSource] = useState<'server' | 'alpaca'>('server');
  const [loading, setLoading] = useState(false);

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const accountResult = await fetchAccount();
      setAccount(accountResult.data);
      setSource(accountResult.source);
      try {
        const systemStatus = await fetchSystemStatus();
        setStatus(systemStatus);
      } catch {
        setStatus(null);
      }
    } catch {
      setAccount(null);
    } finally {
      setLoading(false);
    }
  }, [fetchAccount, fetchSystemStatus]);

  useFocusEffect(
    useCallback(() => {
      loadData();
    }, [loadData]),
  );

  const pnlValue = account ? Number(account.daily_pnl) : 0;
  const pnlColor = pnlValue >= 0 ? colors.success : colors.danger;

  const details = (status?.details ?? {}) as Record<string, boolean>;

  return (
    <ScreenContainer>
      <ScrollView
        refreshControl={<RefreshControl refreshing={loading} onRefresh={loadData} tintColor={colors.brand} />}
      >
        <SectionHeader
          title="Dashboard"
          subtitle={`Last update: ${account ? formatDateTime(account.as_of) : '--'}`}
          rightElement={status ? <StatusPill status={status.status} /> : null}
        />
        <View style={styles.grid}>
          <MetricCard label="Account Value" value={formatCurrency(account?.account_value ?? '--')} />
          <MetricCard label="Buying Power" value={formatCurrency(account?.buying_power ?? '--')} />
          <MetricCard
            label="Daily P&L"
            value={formatCurrency(account?.daily_pnl ?? '--')}
            accent={pnlColor}
          />
          <MetricCard label="Cash" value={formatCurrency(account?.cash ?? '--')} />
        </View>
        <View style={styles.panel}>
          <Text style={styles.panelTitle}>System Status</Text>
          <Text style={styles.panelText}>
            {status ? `Engine: ${details.engine_running ? 'Online' : 'Offline'}` : 'Loading...'}
          </Text>
          <Text style={styles.panelText}>
            {status ? `Kill Switch: ${details.kill_switch_active ? 'Active' : 'Armed'}` : 'Loading...'}
          </Text>
          <Text style={styles.panelText}>
            {status ? `Event Store: ${details.event_store_connected ? 'Connected' : 'Disconnected'}` : 'Loading...'}
          </Text>
          <Text style={styles.panelHint}>Data source: {source === 'alpaca' ? 'Alpaca fallback' : 'API server'}</Text>
        </View>
      </ScrollView>
    </ScreenContainer>
  );
};

const styles = StyleSheet.create({
  grid: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    gap: 12,
  },
  panel: {
    marginTop: 16,
    backgroundColor: colors.panel,
    borderRadius: 18,
    padding: 16,
  },
  panelTitle: {
    color: colors.snow,
    fontFamily: fontFamilies.semiBold,
    fontSize: 16,
    marginBottom: 8,
  },
  panelText: {
    color: colors.cloud,
    fontFamily: fontFamilies.medium,
    fontSize: 13,
    marginBottom: 4,
  },
  panelHint: {
    color: colors.fog,
    fontFamily: fontFamilies.regular,
    fontSize: 11,
    marginTop: 8,
  },
});
