/**
 * How many Gunicorn workers? Load the entitlement endpoint (JWT check + one query),
 * the call other services make most, straight at Gunicorn (bypassing Nginx's rate limit).
 *
 *   TOKEN=$(service token) USER_SUB=<a reader's Keycloak ID>
 *   docker run --rm -i --network paywall_default -e TOKEN -e USER_SUB grafana/k6 run - < k6/entitlements.js
 *
 * Repeat with WEB_CONCURRENCY=1, 3, 9 (docker compose up -d web) and compare.
 */
import http from 'k6/http';
import { check } from 'k6';

const BASE = __ENV.BASE_URL || 'http://web:8000';

export const options = {
  scenarios: { services: { executor: 'constant-vus', vus: 30, duration: '20s' } },
  thresholds: { http_req_failed: ['rate<0.01'] },
};

export default function () {
  const res = http.get(`${BASE}/api/entitlements/${__ENV.USER_SUB}`, {
    headers: { Authorization: `Bearer ${__ENV.TOKEN}` },
  });
  check(res, { 'status is 200': (r) => r.status === 200 });
}
