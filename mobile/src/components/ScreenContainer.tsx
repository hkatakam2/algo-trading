import React from 'react';
import { StyleSheet, View, ViewStyle } from 'react-native';
import { LinearGradient } from 'expo-linear-gradient';

import { colors } from '../theme/colors';

type ScreenContainerProps = {
  children: React.ReactNode;
  style?: ViewStyle;
};

export const ScreenContainer: React.FC<ScreenContainerProps> = ({ children, style }) => {
  return (
    <LinearGradient
      colors={[colors.night, '#11162B', colors.night]}
      style={styles.container}
    >
      <View style={[styles.inner, style]}>{children}</View>
    </LinearGradient>
  );
};

const styles = StyleSheet.create({
  container: {
    flex: 1,
  },
  inner: {
    flex: 1,
    padding: 20,
  },
});
