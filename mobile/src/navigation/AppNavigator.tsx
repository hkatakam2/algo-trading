import React from 'react';
import { NavigationContainer } from '@react-navigation/native';
import { createBottomTabNavigator } from '@react-navigation/bottom-tabs';
import { createNativeStackNavigator } from '@react-navigation/native-stack';
import { Ionicons } from '@expo/vector-icons';
import { SafeAreaProvider } from 'react-native-safe-area-context';

import { useAuth } from '../app/AuthProvider';
import { colors } from '../theme/colors';
import { DashboardScreen } from '../screens/DashboardScreen';
import { KillSwitchScreen } from '../screens/KillSwitchScreen';
import { LoginScreen } from '../screens/LoginScreen';
import { OrdersScreen } from '../screens/OrdersScreen';
import { PositionsScreen } from '../screens/PositionsScreen';
import { SettingsScreen } from '../screens/SettingsScreen';
import { TradeLogScreen } from '../screens/TradeLogScreen';

const Tab = createBottomTabNavigator();
const Stack = createNativeStackNavigator();

const AppTabs = () => (
  <Tab.Navigator
    screenOptions={({ route }) => ({
      headerShown: false,
      tabBarStyle: {
        backgroundColor: colors.night,
        borderTopColor: colors.slate,
      },
      tabBarActiveTintColor: colors.brand,
      tabBarInactiveTintColor: colors.cloud,
      tabBarIcon: ({ color, size }) => {
        const icons: Record<string, keyof typeof Ionicons.glyphMap> = {
          Dashboard: 'pulse',
          Positions: 'briefcase',
          Orders: 'albums',
          Trades: 'swap-horizontal',
          Kill: 'warning',
          Settings: 'settings',
        };
        const icon = icons[route.name] ?? 'ellipse';
        return <Ionicons name={icon} size={size} color={color} />;
      },
    })}
  >
    <Tab.Screen name="Dashboard" component={DashboardScreen} />
    <Tab.Screen name="Positions" component={PositionsScreen} />
    <Tab.Screen name="Orders" component={OrdersScreen} />
    <Tab.Screen name="Trades" component={TradeLogScreen} />
    <Tab.Screen name="Kill" component={KillSwitchScreen} />
    <Tab.Screen name="Settings" component={SettingsScreen} />
  </Tab.Navigator>
);

export const AppNavigator: React.FC = () => {
  const { session, isUnlocked } = useAuth();

  return (
    <SafeAreaProvider>
      <NavigationContainer>
        <Stack.Navigator screenOptions={{ headerShown: false }}>
          {!session || !isUnlocked ? (
            <Stack.Screen name="Auth" component={LoginScreen} />
          ) : (
            <Stack.Screen name="Main" component={AppTabs} />
          )}
        </Stack.Navigator>
      </NavigationContainer>
    </SafeAreaProvider>
  );
};
