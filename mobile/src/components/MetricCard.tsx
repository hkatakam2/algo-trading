import React from 'react';
import { StyleSheet, Text, View } from 'react-native';

import { colors } from '../theme/colors';
import { fontFamilies } from '../theme/typography';

type MetricCardProps = {
  label: string;
  value: string;
  accent?: string;
  hint?: string;
};

export const MetricCard: React.FC<MetricCardProps> = ({ label, value, accent, hint }) => {
  return (
    <View style={styles.card}>
      <Text style={styles.label}>{label}</Text>
      <Text style={[styles.value, accent ? { color: accent } : null]}>{value}</Text>
      {hint ? <Text style={styles.hint}>{hint}</Text> : null}
    </View>
  );
};

const styles = StyleSheet.create({
  card: {
    flex: 1,
    minWidth: 150,
    backgroundColor: colors.panel,
    borderRadius: 18,
    padding: 16,
    marginBottom: 12,
  },
  label: {
    color: colors.cloud,
    fontFamily: fontFamilies.medium,
    fontSize: 13,
    marginBottom: 8,
    textTransform: 'uppercase',
    letterSpacing: 0.8,
  },
  value: {
    color: colors.snow,
    fontFamily: fontFamilies.semiBold,
    fontSize: 22,
  },
  hint: {
    color: colors.cloud,
    fontFamily: fontFamilies.regular,
    fontSize: 12,
    marginTop: 6,
  },
});
