import React, { useCallback, useState } from 'react';
import { Alert, RefreshControl, ScrollView, StyleSheet, Text } from 'react-native';
import { useFocusEffect } from '@react-navigation/native';

import { ActionButton } from '../components/ActionButton';
import { InfoRow } from '../components/InfoRow';
import { ScreenContainer } from '../components/ScreenContainer';
import { SectionHeader } from '../components/SectionHeader';
import { useApi } from '../hooks/useApi';
import { OrderResponse } from '../types/api';
import { colors } from '../theme/colors';
import { formatCurrency, formatDateTime, formatNumber } from '../utils/format';

export const OrdersScreen: React.FC = () => {
  const { fetchOrders, cancelOrder } = useApi();
  const [orders, setOrders] = useState<OrderResponse[]>([]);
  const [source, setSource] = useState<'server' | 'alpaca'>('server');
  const [loading, setLoading] = useState(false);

  const loadOrders = useCallback(async () => {
    setLoading(true);
    try {
      const result = await fetchOrders();
      setOrders(result.data);
      setSource(result.source);
    } finally {
      setLoading(false);
    }
  }, [fetchOrders]);

  useFocusEffect(
    useCallback(() => {
      loadOrders();
    }, [loadOrders]),
  );

  const handleCancel = (orderId: string, symbol: string) => {
    Alert.alert('Cancel order', `Cancel order for ${symbol}?`, [
      { text: 'Keep', style: 'cancel' },
      {
        text: 'Cancel',
        style: 'destructive',
        onPress: async () => {
          await cancelOrder(orderId);
          await loadOrders();
        },
      },
    ]);
  };

  return (
    <ScreenContainer>
      <ScrollView
        refreshControl={<RefreshControl refreshing={loading} onRefresh={loadOrders} tintColor={colors.brand} />}
      >
        <SectionHeader
          title="Orders"
          subtitle={`Active orders · ${source === 'alpaca' ? 'Alpaca fallback' : 'API server'}`}
        />
        {orders.length === 0 ? (
          <Text style={styles.empty}>No active orders.</Text>
        ) : (
          orders.map((order) => (
            <InfoRow
              key={order.id}
              title={`${order.symbol} · ${order.side.toUpperCase()}`}
              subtitle={`Placed ${formatDateTime(order.created_at)}`}
              rightElement={
                <ActionButton
                  label="Cancel"
                  onPress={() => handleCancel(order.id, order.symbol)}
                  variant="ghost"
                />
              }
              items={[
                { label: 'Qty', value: formatNumber(order.quantity) },
                { label: 'Type', value: order.type.toUpperCase() },
                {
                  label: 'Limit',
                  value: order.limit_price ? formatCurrency(order.limit_price) : '--',
                },
                {
                  label: 'Filled',
                  value: formatNumber(order.filled_qty),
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
  empty: {
    color: colors.cloud,
    textAlign: 'center',
    marginTop: 40,
  },
});
