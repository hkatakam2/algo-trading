import React from 'react';
import { StyleSheet, Text, View } from 'react-native';

import { colors } from '../theme/colors';
import { fontFamilies } from '../theme/typography';

type SectionHeaderProps = {
  title: string;
  subtitle?: string;
  rightElement?: React.ReactNode;
};

export const SectionHeader: React.FC<SectionHeaderProps> = ({ title, subtitle, rightElement }) => {
  return (
    <View style={styles.container}>
      <View>
        <Text style={styles.title}>{title}</Text>
        {subtitle ? <Text style={styles.subtitle}>{subtitle}</Text> : null}
      </View>
      {rightElement}
    </View>
  );
};

const styles = StyleSheet.create({
  container: {
    flexDirection: 'row',
    alignItems: 'flex-end',
    justifyContent: 'space-between',
    marginBottom: 12,
  },
  title: {
    color: colors.snow,
    fontFamily: fontFamilies.semiBold,
    fontSize: 20,
  },
  subtitle: {
    color: colors.cloud,
    fontFamily: fontFamilies.regular,
    fontSize: 12,
    marginTop: 4,
  },
});
