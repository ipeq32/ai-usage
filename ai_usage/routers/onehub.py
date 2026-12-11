"""One Hub (MartialBE/one-hub): the signed-in user's last eight days and balance.

Checked against MartialBE/one-hub @387f8bf:
- Port 3000 (common/config/config.go:L33). Auth: the user's access token in Authorization;
  ValidateAccessToken strips one "Bearer " and looks the rest up (middleware/auth.go:L15-51;
  model/user.go:L412-422). No header at all is HTTP 401; a wrong token is HTTP 200 with
  success:false and "access token 无效" (middleware/auth.go:L24-50), which this reader raises as a
  401 so the refused-key guard holds it back.
- Not New API compatible: there is no /api/data/self route (router/api-router.go), so the
  newapi kind cannot read it.
- GET /api/user/dashboard (router/api-router.go:L75; controller/user.go:L285-307) covers today
  and the 7 days before it, in the server's local days, per model. Rows come from
  GetUserModelStatisticsByPeriod (model/statistics.go:L22-45) into LogStatisticGroupModel, which
  has no JSON tags (model/log.go:L255-267), so the keys are Go field names: Date ("YYYY-MM-DD"
  from strftime/TO_CHAR, or the raw DATE column on MySQL), ModelName, RequestCount, Quota,
  PromptTokens, CompletionTokens, RequestTime. The statistics table is refreshed every 10 minutes
  from the request log (cron/main.go:L52-59).
- GET /api/user/self (router/api-router.go:L81; controller/user.go:L371-386) returns the user with
  quota (balance left), used_quota, request_count and group (model/user.go:L20-50). It also returns
  access_token (only the password is omitted, model/user.go:L84-96); that field is never read here.
- USD = quota / QuotaPerUnit, 500000 by default (common/config/constants.go:L26); the public
  GET /api/status reports it as quota_per_unit (router/api-router.go:L28; controller/misc.go:L17-46).
Never called: GET /api/user/token (it issues a new access token and writes it,
router/api-router.go:L85; controller/user.go:L309-342) and /api/channel/update_balance.
UNVERIFIED: the unit of RequestTime, so no latency is shown.
"""

from functools import partial

from . import Router
from . import _hub

NAME = 'One Hub'

traffic = partial(_hub.traffic, NAME)
limits = partial(_hub.limits, NAME, 'onehub')
whoami = partial(_hub.whoami, NAME)

ROUTER = Router(
    kind='onehub', name=NAME, port=3000, whoami=whoami, traffic=traffic, limits=limits, verified=False,
    token_hint='The access token from your One Hub profile (Generate access token), not an sk- relay key.',
    notes='One Hub reports only today and the 7 days before it per model, so longer periods show those 8 days, '
          'and costs use the server’s quota_per_unit (500000 per USD by default).',
)
