import { useCallback, useMemo } from 'react';

import { useAuth } from '../app/AuthProvider';
import { REQUEST_TIMEOUT_MS } from '../config/constants';
import { AlpacaClient } from '../services/alpaca';
import { fetchWithTimeout, isNetworkError } from '../services/http';
import {
  AccountResponse,
  OrderResponse,
  PositionResponse,
  KillSwitchStatusResponse,
  SystemStatusResponse,
  TradeResponse,
  TokenResponse,
} from '../types/api';

async function parseJson<T>(response: Response): Promise<T> {
  const data = await response.json();
  return data as T;
}

export function useApi() {
  const { session, updateTokens, signOut, serverConfig, alpacaConfig } = useAuth();

  const alpacaClient = useMemo(() => {
    return AlpacaClient.isValidConfig(alpacaConfig) ? new AlpacaClient(alpacaConfig) : null;
  }, [alpacaConfig]);

  const requestServer = useCallback(
    async (path: string, options: RequestInit = {}): Promise<Response> => {
      if (!session) {
        throw new Error('not_authenticated');
      }
      const url = `${serverConfig.serverUrl}${path}`;
      const response = await fetchWithTimeout(
        url,
        {
          ...options,
          headers: {
            'Content-Type': 'application/json',
            Authorization: `Bearer ${session.accessToken}`,
            ...(options.headers ?? {}),
          },
        },
        REQUEST_TIMEOUT_MS,
      );
      if (response.status !== 401) {
        return response;
      }

      if (!session.refreshToken) {
        await signOut();
        throw new Error('refresh_missing');
      }

      const refreshed = await fetchWithTimeout(
        `${serverConfig.serverUrl}/auth/refresh`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ refresh_token: session.refreshToken }),
        },
        REQUEST_TIMEOUT_MS,
      );

      if (!refreshed.ok) {
        await signOut();
        throw new Error('refresh_failed');
      }

      const tokens = await parseJson<TokenResponse>(refreshed);
      const updated = {
        accessToken: tokens.access_token,
        refreshToken: tokens.refresh_token,
        accessExpiresAt: tokens.access_expires_at,
        refreshExpiresAt: tokens.refresh_expires_at,
      };
      await updateTokens(updated);

      const retry = await fetchWithTimeout(
        url,
        {
          ...options,
          headers: {
            'Content-Type': 'application/json',
            Authorization: `Bearer ${updated.accessToken}`,
            ...(options.headers ?? {}),
          },
        },
        REQUEST_TIMEOUT_MS,
      );
      return retry;
    },
    [serverConfig.serverUrl, session, signOut, updateTokens],
  );

  const requestJson = useCallback(
    async <T,>(path: string, options: RequestInit = {}): Promise<T> => {
      const response = await requestServer(path, options);
      if (!response.ok) {
        const detail = await response.text();
        throw new Error(`api_error_${response.status}_${detail}`);
      }
      return parseJson<T>(response);
    },
    [requestServer],
  );

  const withFallback = useCallback(
    async <T,>(
      operation: () => Promise<T>,
      fallback: (() => Promise<T>) | null,
    ): Promise<{ data: T; source: 'server' | 'alpaca' }>
      => {
        try {
          return { data: await operation(), source: 'server' };
        } catch (error) {
          if (!fallback) {
            throw error;
          }
          if (isNetworkError(error) || (error instanceof Error && error.message.includes('api_error_5')))
            {
              return { data: await fallback(), source: 'alpaca' };
            }
          throw error;
        }
      },
    [],
  );

  const login = useCallback(
    async (username: string, password: string): Promise<TokenResponse> => {
      const response = await fetchWithTimeout(
        `${serverConfig.serverUrl}/auth/login`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ username, password }),
        },
        REQUEST_TIMEOUT_MS,
      );

      if (!response.ok) {
        const detail = await response.text();
        throw new Error(`login_failed_${response.status}_${detail}`);
      }
      return parseJson<TokenResponse>(response);
    },
    [serverConfig.serverUrl],
  );

  const fetchAccount = useCallback(async () => {
    return withFallback(
      () => requestJson<AccountResponse>('/account'),
      alpacaClient ? () => alpacaClient.fetchAccount() : null,
    );
  }, [alpacaClient, requestJson, withFallback]);

  const fetchSystemStatus = useCallback(async () => {
    const response = await requestJson<SystemStatusResponse>('/system/status');
    return response;
  }, [requestJson]);

  const fetchPositions = useCallback(async () => {
    return withFallback(
      () => requestJson<PositionResponse[]>('/positions'),
      alpacaClient ? () => alpacaClient.fetchPositions() : null,
    );
  }, [alpacaClient, requestJson, withFallback]);

  const closePosition = useCallback(
    async (symbol: string, reason: string) => {
      return withFallback(
        async () => {
          await requestJson(`/positions/${symbol}/close`, {
            method: 'POST',
            body: JSON.stringify({ reason }),
          });
          return null;
        },
        alpacaClient ? () => alpacaClient.closePosition(symbol) : null,
      );
    },
    [alpacaClient, requestJson, withFallback],
  );

  const closeAllPositions = useCallback(
    async (positions: PositionResponse[]) => {
      try {
        for (const position of positions) {
          await requestJson(`/positions/${position.symbol}/close`, {
            method: 'POST',
            body: JSON.stringify({ reason: 'manual_close_all' }),
          });
        }
        return null;
      } catch (error) {
        if (
          alpacaClient &&
          (isNetworkError(error) || (error instanceof Error && error.message.includes('api_error_5')))
        ) {
          await alpacaClient.closeAllPositions();
          return null;
        }
        throw error;
      }
    },
    [alpacaClient, requestJson],
  );

  const fetchOrders = useCallback(async () => {
    return withFallback(
      () => requestJson<OrderResponse[]>('/orders'),
      alpacaClient ? () => alpacaClient.fetchOrders() : null,
    );
  }, [alpacaClient, requestJson, withFallback]);

  const cancelOrder = useCallback(
    async (orderId: string) => {
      return withFallback(
        async () => {
          await requestJson(`/orders/${orderId}/cancel`, { method: 'POST' });
          return null;
        },
        alpacaClient ? () => alpacaClient.cancelOrder(orderId) : null,
      );
    },
    [alpacaClient, requestJson, withFallback],
  );

  const cancelAllOrders = useCallback(async () => {
    try {
      const orders = await requestJson<OrderResponse[]>('/orders');
      for (const order of orders) {
        await requestJson(`/orders/${order.id}/cancel`, { method: 'POST' });
      }
    } catch (error) {
      if (
        alpacaClient &&
        (isNetworkError(error) || (error instanceof Error && error.message.includes('api_error_5')))
      ) {
        await alpacaClient.cancelAllOrders();
        return;
      }
      throw error;
    }
  }, [alpacaClient, requestJson]);

  const fetchTrades = useCallback(async (params?: { start?: string; end?: string }) => {
    const query =
      params?.start || params?.end
        ? `?start=${encodeURIComponent(params?.start ?? '')}&end=${encodeURIComponent(params?.end ?? '')}`
        : '';
    return requestJson<TradeResponse[]>(`/trades${query}`);
  }, [requestJson]);

  const verifyMfa = useCallback(async (code: string) => {
    return requestJson<{ verified: boolean }>('/mfa/verify', {
      method: 'POST',
      body: JSON.stringify({ code }),
    });
  }, [requestJson]);

  const activateKillSwitch = useCallback(
    async (payload: { reason: string; operator?: string; mfaCode: string }) => {
      return requestJson('/kill-switch/activate', {
        method: 'POST',
        body: JSON.stringify({
          reason: payload.reason,
          operator: payload.operator,
          mfa_code: payload.mfaCode,
        }),
      });
    },
    [requestJson],
  );

  const fetchKillSwitchStatus = useCallback(async () => {
    return requestJson<KillSwitchStatusResponse>('/kill-switch');
  }, [requestJson]);

  return {
    login,
    fetchAccount,
    fetchSystemStatus,
    fetchPositions,
    closePosition,
    closeAllPositions,
    fetchOrders,
    cancelOrder,
    cancelAllOrders,
    fetchTrades,
    verifyMfa,
    activateKillSwitch,
    fetchKillSwitchStatus,
    alpacaClient,
  };
}
