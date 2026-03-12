import React, { useCallback, useState } from 'react';
import { RefreshControl, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';
import { useFocusEffect } from '@react-navigation/native';

import { ActionButton } from '../components/ActionButton';
import { InfoRow } from '../components/InfoRow';
import { ScreenContainer } from '../components/ScreenContainer';
import { SectionHeader } from '../components/SectionHeader';
import { useApi } from '../hooks/useApi';
import { TradeResponse } from '../types/api';
import { colors } from '../theme/colors';
import { fontFamilies } from '../theme/typography';
import { formatCurrency, formatDateTime, formatNumber } from '../utils/format';

export const TradeLogScreen: React.FC = () => {
  const { fetchTrades } = useApi();
  const [trades, setTrades] = useState<TradeResponse[]>([]);
  const [loading, setLoading] = useState(false);
  const [start, setStart] = useState('');
  const [end, setEnd] = useState('');

  const loadTrades = useCallback(async () => {
    setLoading(true);
    try {
      const result = await fetchTrades();
      setTrades(result);
    } catch {
      setTrades([]);
    } finally {
      setLoading(false);
    }
  }, [fetchTrades]);

  const handleSearch = async () => {
    setLoading(true);
    try {
      const result = await fetchTrades({ start: start || undefined, end: end || undefined });
      setTrades(result);
    } catch {
      setTrades([]);
    } finally {
      setLoading(false);
    }
  };

  useFocusEffect(
    useCallback(() => {
      loadTrades();
    }, [loadTrades]),
  );

  return (
    <ScreenContainer>
      <ScrollView
        refreshControl={<RefreshControl refreshing={loading} onRefresh={loadTrades} tintColor={colors.brand} />}
      >
        <SectionHeader title="Trade Log" subtitle="Today by default. Enter dates to search history." />
        <View style={styles.searchRow}>
          <View style={styles.field}>
            <Text style={styles.label}>Start (YYYY-MM-DD)</Text>
            <TextInput
              style={styles.input}
              placeholder="2026-03-01"
              placeholderTextColor={colors.cloud}
              value={start}
              onChangeText={setStart}
            />
          </View>
          <View style={styles.field}>
            <Text style={styles.label}>End (YYYY-MM-DD)</Text>
            <TextInput
              style={styles.input}
              placeholder="2026-03-12"
              placeholderTextColor={colors.cloud}
              value={end}
              onChangeText={setEnd}
            />
          </View>
        </View>
        <ActionButton label="Search" onPress={handleSearch} variant="secondary" />
        {trades.length === 0 ? (
          <Text style={styles.empty}>No trades for this range.</Text>
        ) : (
          trades.map((trade, index) => (
            <InfoRow
              key={`${trade.symbol}-${trade.exit_time ?? index}`}
              title={`${trade.symbol} · ${trade.side.toUpperCase()}`}
              subtitle={`Entry ${formatDateTime(trade.entry_time)} → Exit ${formatDateTime(trade.exit_time)}`}
              items={[
                { label: 'Qty', value: formatNumber(trade.quantity) },
                { label: 'Entry', value: formatCurrency(trade.entry_price) },
                { label: 'Exit', value: formatCurrency(trade.exit_price) },
                {
                  label: 'P&L',
                  value: formatCurrency(trade.pnl),
                  accent: Number(trade.pnl) >= 0 ? colors.success : colors.danger,
                },
              ]}
            />
          ))
        )}
      </ScrollView>
    </ScreenContainer>
  );
};

const styles = StyleSheet.create({
  searchRow: {
    flexDirection: 'row',
    gap: 12,
    marginBottom: 12,
  },
  field: {
    flex: 1,
  },
  label: {
    fontFamily: fontFamilies.medium,
    color: colors.cloud,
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
  },
  empty: {
    color: colors.cloud,
    textAlign: 'center',
    marginTop: 32,
  },
});
