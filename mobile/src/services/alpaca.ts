import { REQUEST_TIMEOUT_MS } from '../config/constants';
import { AccountResponse, OrderResponse, PositionResponse } from '../types/api';
import { fetchWithTimeout } from './http';

export type AlpacaConfig = {
  baseUrl: string;
  keyId: string;
  secretKey: string;
};

export class AlpacaClient {
  constructor(private config: AlpacaConfig) {}

  static isValidConfig(config: AlpacaConfig | null): config is AlpacaConfig {
    return !!config?.keyId && !!config?.secretKey && !!config?.baseUrl;
  }

  private headers(): HeadersInit {
    return {
      'APCA-API-KEY-ID': this.config.keyId,
      'APCA-API-SECRET-KEY': this.config.secretKey,
    };
  }

  private async request(path: string, options: RequestInit = {}): Promise<Response> {
    const url = `${this.config.baseUrl}${path}`;
    return fetchWithTimeout(
      url,
      {
        ...options,
        headers: {
          ...this.headers(),
          ...(options.headers ?? {}),
        },
      },
      REQUEST_TIMEOUT_MS,
    );
  }

  async fetchAccount(): Promise<AccountResponse> {
    const response = await this.request('/v2/account');
    if (!response.ok) {
      throw new Error(`alpaca_account_failed_${response.status}`);
    }
    const data = await response.json();
    const cash = parseFloat(data.cash ?? '0');
    const portfolioValue = parseFloat(data.portfolio_value ?? '0');
    const positionsValue = portfolioValue - cash;
    return {
      account_value: String(data.equity ?? '0'),
      buying_power: String(data.buying_power ?? '0'),
      cash: String(data.cash ?? '0'),
      positions_value: positionsValue.toFixed(2),
      daily_pnl: '0',
      daily_realized_pnl: '0',
      daily_unrealized_pnl: '0',
      as_of: new Date().toISOString(),
    };
  }

  async fetchPositions(): Promise<PositionResponse[]> {
    const response = await this.request('/v2/positions');
    if (!response.ok) {
      throw new Error(`alpaca_positions_failed_${response.status}`);
    }
    const data = await response.json();
    return (data ?? []).map((pos: any) => ({
      symbol: pos.symbol,
      quantity: String(pos.qty ?? '0'),
      avg_entry_price: String(pos.avg_entry_price ?? '0'),
      current_price: String(pos.current_price ?? pos.lastday_price ?? '0'),
      unrealized_pnl: String(pos.unrealized_pl ?? '0'),
      realized_pnl: String(pos.realized_pl ?? '0'),
      strategy_id: null,
    }));
  }

  async fetchOrders(): Promise<OrderResponse[]> {
    const response = await this.request('/v2/orders?status=open&direction=desc');
    if (!response.ok) {
      throw new Error(`alpaca_orders_failed_${response.status}`);
    }
    const data = await response.json();
    return (data ?? []).map((order: any) => ({
      id: order.id,
      broker_id: order.id,
      client_order_id: order.client_order_id ?? order.id,
      symbol: order.symbol,
      side: order.side,
      type: order.type,
      quantity: String(order.qty ?? '0'),
      limit_price: order.limit_price ? String(order.limit_price) : null,
      stop_price: order.stop_price ? String(order.stop_price) : null,
      time_in_force: order.time_in_force,
      status: order.status,
      filled_qty: String(order.filled_qty ?? '0'),
      avg_fill_price: order.filled_avg_price ? String(order.filled_avg_price) : null,
      strategy_id: 'alpaca',
      created_at: order.created_at,
      updated_at: order.updated_at,
    }));
  }

  async cancelOrder(orderId: string): Promise<void> {
    const response = await this.request(`/v2/orders/${orderId}`, { method: 'DELETE' });
    if (!response.ok) {
      throw new Error(`alpaca_cancel_failed_${response.status}`);
    }
  }

  async cancelAllOrders(): Promise<void> {
    const response = await this.request('/v2/orders?status=open', { method: 'DELETE' });
    if (!response.ok) {
      throw new Error(`alpaca_cancel_all_failed_${response.status}`);
    }
  }

  async closePosition(symbol: string): Promise<void> {
    const response = await this.request(`/v2/positions/${symbol}`, { method: 'DELETE' });
    if (!response.ok) {
      throw new Error(`alpaca_close_failed_${response.status}`);
    }
  }

  async closeAllPositions(): Promise<void> {
    const response = await this.request('/v2/positions', { method: 'DELETE' });
    if (!response.ok) {
      throw new Error(`alpaca_close_all_failed_${response.status}`);
    }
  }
}
