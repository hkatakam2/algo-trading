import http from 'k6/http';
import { check, sleep } from 'k6';

const BASE_URL = (__ENV.API_BASE_URL || 'https://localhost').replace(/\/+$/, '');
const USERNAME = __ENV.API_USERNAME || __ENV.ALGO_API_ADMIN_USERNAME || 'admin';
const PASSWORD = __ENV.API_PASSWORD || __ENV.ALGO_API_ADMIN_PASSWORD || 'admin';
const INSECURE = (__ENV.API_INSECURE || '').toLowerCase() === 'true' || BASE_URL.includes('localhost');

export const options = {
  vus: Number.parseInt(__ENV.VUS || '5', 10),
  duration: __ENV.DURATION || '2m',
  insecureSkipTLSVerify: INSECURE,
  thresholds: {
    http_req_failed: ['rate<0.01'],
    http_req_duration: ['p(95)<800', 'p(99)<1500'],
  },
};

export function setup() {
  const payload = JSON.stringify({ username: USERNAME, password: PASSWORD });
  const res = http.post(`${BASE_URL}/auth/login`, payload, {
    headers: { 'Content-Type': 'application/json' },
  });

  const ok = check(res, {
    'login status 200': (r) => r.status === 200,
    'login has tokens': (r) => !!r.json('access_token') && !!r.json('refresh_token'),
  });

  if (!ok) {
    throw new Error(`login_failed status=${res.status} body=${res.body}`);
  }

  return {
    accessToken: res.json('access_token'),
    refreshToken: res.json('refresh_token'),
  };
}

export default function (data) {
  let accessToken = data.accessToken;
  let refreshToken = data.refreshToken;

  const headers = {
    Authorization: `Bearer ${accessToken}`,
  };

  const responses = http.batch([
    ['GET', `${BASE_URL}/system/status`, null, { headers }],
    ['GET', `${BASE_URL}/account`, null, { headers }],
    ['GET', `${BASE_URL}/positions`, null, { headers }],
    ['GET', `${BASE_URL}/orders`, null, { headers }],
    ['GET', `${BASE_URL}/trades`, null, { headers }],
    ['GET', `${BASE_URL}/kill-switch`, null, { headers }],
  ]);

  for (const response of responses) {
    check(response, {
      'response status 200': (r) => r.status === 200,
    });
  }

  if (Math.random() < 0.1) {
    const refreshRes = http.post(
      `${BASE_URL}/auth/refresh`,
      JSON.stringify({ refresh_token: refreshToken }),
      {
        headers: { 'Content-Type': 'application/json' },
      }
    );

    if (refreshRes.status === 200) {
      accessToken = refreshRes.json('access_token') || accessToken;
      refreshToken = refreshRes.json('refresh_token') || refreshToken;
    }
  }

  sleep(1);
}
