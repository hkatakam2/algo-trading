import React from 'react';
import { StyleSheet, Text, View } from 'react-native';

import { colors } from '../theme/colors';
import { fontFamilies } from '../theme/typography';

const palette: Record<string, string> = {
  GREEN: colors.success,
  YELLOW: colors.warning,
  RED: colors.danger,
};

type StatusPillProps = {
  status: 'GREEN' | 'YELLOW' | 'RED';
  label?: string;
};

export const StatusPill: React.FC<StatusPillProps> = ({ status, label }) => {
  const color = palette[status] ?? colors.cloud;
  return (
    <View style={[styles.pill, { borderColor: color }]}>
      <View style={[styles.dot, { backgroundColor: color }]} />
      <Text style={[styles.text, { color }]}>{label ?? status}</Text>
    </View>
  );
};

const styles = StyleSheet.create({
  pill: {
    flexDirection: 'row',
    alignItems: 'center',
    borderWidth: 1,
    paddingHorizontal: 12,
    paddingVertical: 6,
    borderRadius: 999,
    backgroundColor: 'rgba(255,255,255,0.04)',
  },
  dot: {
    width: 8,
    height: 8,
    borderRadius: 999,
    marginRight: 6,
  },
  text: {
    fontFamily: fontFamilies.semiBold,
    fontSize: 12,
  },
});
