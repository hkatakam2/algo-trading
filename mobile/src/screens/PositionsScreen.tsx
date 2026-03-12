import React, { useCallback, useState } from 'react';
import { Alert, RefreshControl, ScrollView, StyleSheet, Text } from 'react-native';
import { useFocusEffect } from '@react-navigation/native';

import { ActionButton } from '../components/ActionButton';
import { InfoRow } from '../components/InfoRow';
import { ScreenContainer } from '../components/ScreenContainer';
import { SectionHeader } from '../components/SectionHeader';
import { useApi } from '../hooks/useApi';
import { PositionResponse } from '../types/api';
import { colors } from '../theme/colors';
import { formatCurrency, formatNumber } from '../utils/format';

export const PositionsScreen: React.FC = () => {
  const { fetchPositions, closePosition, closeAllPositions } = useApi();
  const [positions, setPositions] = useState<PositionResponse[]>([]);
  const [source, setSource] = useState<'server' | 'alpaca'>('server');
  const [loading, setLoading] = useState(false);

  const loadPositions = useCallback(async () => {
    setLoading(true);
    try {
      const result = await fetchPositions();
      setPositions(result.data);
      setSource(result.source);
    } finally {
      setLoading(false);
    }
  }, [fetchPositions]);

  useFocusEffect(
    useCallback(() => {
      loadPositions();
    }, [loadPositions]),
  );

  const handleClosePosition = (symbol: string) => {
    Alert.alert('Close position', `Close ${symbol} at market?`, [
      { text: 'Cancel', style: 'cancel' },
      {
        text: 'Close',
        style: 'destructive',
        onPress: async () => {
          await closePosition(symbol, 'manual_close');
          await loadPositions();
        },
      },
    ]);
  };

  const handleCloseAll = () => {
    Alert.alert('Close all positions', 'This will submit market orders for all open positions.', [
      { text: 'Cancel', style: 'cancel' },
      {
        text: 'Close All',
        style: 'destructive',
        onPress: async () => {
          await closeAllPositions(positions);
          await loadPositions();
        },
      },
    ]);
  };

  return (
    <ScreenContainer>
      <ScrollView
        refreshControl={<RefreshControl refreshing={loading} onRefresh={loadPositions} tintColor={colors.brand} />}
      >
        <SectionHeader
          title="Positions"
          subtitle={`Data source: ${source === 'alpaca' ? 'Alpaca fallback' : 'API server'}`}
          rightElement={
            <ActionButton
              label="Close All"
              onPress={handleCloseAll}
              variant="danger"
              disabled={positions.length === 0}
            />
          }
        />
        {positions.length === 0 ? (
          <Text style={styles.empty}>No open positions.</Text>
        ) : (
          positions.map((position) => {
            const pnl = Number(position.unrealized_pnl);
            return (
              <InfoRow
                key={position.symbol}
                title={position.symbol}
                subtitle={position.strategy_id ?? 'manual'}
                rightElement={
                  <ActionButton
                    label="Close"
                    onPress={() => handleClosePosition(position.symbol)}
                    variant="ghost"
                  />
                }
                items={[
                  { label: 'Qty', value: formatNumber(position.quantity) },
                  { label: 'Entry', value: formatCurrency(position.avg_entry_price) },
                  { label: 'Current', value: formatCurrency(position.current_price) },
                  {
                    label: 'Unrealized',
                    value: formatCurrency(position.unrealized_pnl),
                    accent: pnl >= 0 ? colors.success : colors.danger,
                  },
                ]}
              />
            );
          })
        )}
      </ScrollView>
    </ScreenContainer>
  );
};

const styles = StyleSheet.create({
  empty: {
    color: colors.cloud,
    textAlign: 'center',
    marginTop: 40,
  },
});
