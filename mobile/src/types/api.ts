export type TokenResponse = {
  access_token: string;
  refresh_token: string;
  token_type: string;
  access_expires_at: string;
  refresh_expires_at: string;
};

export type AccountResponse = {
  account_value: string;
  buying_power: string;
  cash: string;
  positions_value: string;
  daily_pnl: string;
  daily_realized_pnl: string;
  daily_unrealized_pnl: string;
  as_of: string;
};

export type PositionResponse = {
  symbol: string;
  quantity: string;
  avg_entry_price: string;
  current_price: string;
  unrealized_pnl: string;
  realized_pnl: string;
  strategy_id: string | null;
};

export type OrderResponse = {
  id: string;
  broker_id: string | null;
  client_order_id: string;
  symbol: string;
  side: string;
  type: string;
  quantity: string;
  limit_price: string | null;
  stop_price: string | null;
  time_in_force: string;
  status: string;
  filled_qty: string;
  avg_fill_price: string | null;
  strategy_id: string;
  created_at: string;
  updated_at: string;
};

export type TradeResponse = {
  symbol: string;
  side: string;
  quantity: string;
  entry_time: string | null;
  exit_time: string | null;
  entry_price: string;
  exit_price: string;
  pnl: string;
  slippage: string;
  fees: string;
  strategy_id: string;
};

export type SystemStatusResponse = {
  status: 'GREEN' | 'YELLOW' | 'RED';
  details: Record<string, unknown>;
  timestamp: string;
};

export type KillSwitchStatusResponse = {
  active: boolean;
  safe_mode: boolean;
  triggered_at: string | null;
  triggered_by: string | null;
  reason: string | null;
  details: Record<string, unknown>;
  reset_at: string | null;
  reset_by: string | null;
  reset_reason: string | null;
};
