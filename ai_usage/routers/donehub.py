"""Done Hub (deanxv/done-hub, a One Hub fork): the signed-in user's last eight days and balance.

Checked against deanxv/done-hub @8e2878a:
- Port 3000 (common/config/config.go:L110). Auth as in One Hub: the access token in
  Authorization, one "Bearer " stripped (middleware/auth.go:L15-53; model/user.go:L613-623). No
  header is HTTP 401; a wrong token is HTTP 200 with success:false and "access token 无效"
  (middleware/auth.go:L25-52), raised here as a 401 for the refused-key guard. The self routes
  also run SessionSecurity, which only sets response headers (middleware/security.go:L21-43).
- Not New API compatible: no /api/data/self route (router/api-router.go).
- GET /api/user/dashboard (router/api-router.go:L88; controller/user.go:L456-485): today and the
  7 days before it in the TZ zone, per model, from GetUserModelStatisticsByPeriod
  (model/statistics.go:L24-50), which formats the date as YYYY-MM-DD on every database. Rows are
  LogStatisticGroupModel without JSON tags (model/log.go:L579-592): Date, ModelName, RequestCount,
  Quota, CostQuota, PromptTokens, CompletionTokens, RequestTime. Quota is what the user was
  charged; CostQuota is not used.
- GET /api/user/self (router/api-router.go:L94; controller/user.go:L549-579) returns quota,
  used_quota, request_count, group (model/user.go:L21-53) and also access_token, which is never
  read here.
- USD = quota / QuotaPerUnit, 500000 by default (common/config/constants.go:L32); GET /api/status
  reports quota_per_unit without a key (router/api-router.go:L33; controller/misc.go:L24-59).
Never called: GET /api/user/token (it issues and stores a new access token,
router/api-router.go:L99) and /api/channel/update_balance.
UNVERIFIED: the unit of RequestTime, so no latency is shown.
"""

from functools import partial

from . import Router
from . import _hub

NAME = 'Done Hub'

traffic = partial(_hub.traffic, NAME)
limits = partial(_hub.limits, NAME, 'donehub')
whoami = partial(_hub.whoami, NAME)

ROUTER = Router(
    kind='donehub', name=NAME, port=3000, whoami=whoami, traffic=traffic, limits=limits, verified=False,
    token_hint='The access token from your Done Hub profile (Generate access token), not an sk- relay key.',
    notes='Done Hub reports only today and the 7 days before it per model, so longer periods show those 8 days, '
          'and costs use the server’s quota_per_unit (500000 per USD by default).',
)
