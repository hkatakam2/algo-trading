import React from 'react';
import { StyleSheet, Text, View } from 'react-native';

import { colors } from '../theme/colors';
import { fontFamilies } from '../theme/typography';

export type InfoRowItem = {
  label: string;
  value: string;
  accent?: string;
};

type InfoRowProps = {
  title: string;
  subtitle?: string;
  items: InfoRowItem[];
  rightElement?: React.ReactNode;
};

export const InfoRow: React.FC<InfoRowProps> = ({ title, subtitle, items, rightElement }) => {
  return (
    <View style={styles.card}>
      <View style={styles.header}>
        <View>
          <Text style={styles.title}>{title}</Text>
          {subtitle ? <Text style={styles.subtitle}>{subtitle}</Text> : null}
        </View>
        {rightElement}
      </View>
      <View style={styles.grid}>
        {items.map((item) => (
          <View key={item.label} style={styles.item}>
            <Text style={styles.itemLabel}>{item.label}</Text>
            <Text style={[styles.itemValue, item.accent ? { color: item.accent } : null]}>
              {item.value}
            </Text>
          </View>
        ))}
      </View>
    </View>
  );
};

const styles = StyleSheet.create({
  card: {
    backgroundColor: colors.panel,
    borderRadius: 18,
    padding: 16,
    marginBottom: 14,
  },
  header: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    marginBottom: 12,
  },
  title: {
    color: colors.snow,
    fontFamily: fontFamilies.semiBold,
    fontSize: 18,
  },
  subtitle: {
    color: colors.cloud,
    fontFamily: fontFamilies.regular,
    fontSize: 12,
    marginTop: 2,
  },
  grid: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    gap: 12,
  },
  item: {
    minWidth: '45%',
  },
  itemLabel: {
    color: colors.cloud,
    fontFamily: fontFamilies.medium,
    fontSize: 11,
    textTransform: 'uppercase',
    letterSpacing: 0.6,
  },
  itemValue: {
    color: colors.snow,
    fontFamily: fontFamilies.semiBold,
    fontSize: 14,
    marginTop: 4,
  },
});
