"""Warp AI request limit and bonus credits, read with a Warp API key (wk-...).

CodexBar fb5adb1a, Sources/CodexBarCore/Providers/Warp/WarpUsageFetcher.swift:
  :132-136  POST https://app.warp.dev/graphql/v2?op=GetRequestLimitInfo; User-Agent "Warp/1.0" is required
            (the edge limiter answers 429 to any other agent)
  :138-168  the read-only GraphQL query GetRequestLimitInfo
  :175-207  headers: bearer, x-warp-client-id: warp-app, x-warp-os-category/-name/-version; body
            {query, variables.requestContext.{clientContext, osContext}, operationName}
  :238-290  data.user.user.requestLimitInfo.{isUnlimited, requestLimit, requestsUsedSinceLastRefresh (USED),
            nextRefreshTime ISO}; a non-empty "errors" list is a failure
  :305-355  bonus grants from user.bonusGrants and workspaces[].bonusGrantsInfo.grants:
            {requestCreditsGranted, requestCreditsRemaining, expiration}; numbers may be strings
CodexBar sends os "macOS" and the macOS version; this module sends "Linux" and "unknown" (UNVERIFIED that the
server accepts them; Warp ships a Linux app).
"""

from . import MONTH, LimitError, Provider, Report, account, balance, bearer, request_json, timestamp, window

URL = 'https://app.warp.dev/graphql/v2?op=GetRequestLimitInfo'
QUERY = """query GetRequestLimitInfo($requestContext: RequestContext!) {
  user(requestContext: $requestContext) {
    __typename
    ... on UserOutput {
      user {
        requestLimitInfo {
          isUnlimited
          nextRefreshTime
          requestLimit
          requestsUsedSinceLastRefresh
        }
        bonusGrants {
          requestCreditsGranted
          requestCreditsRemaining
          expiration
        }
        workspaces {
          bonusGrantsInfo {
            grants {
              requestCreditsGranted
              requestCreditsRemaining
              expiration
            }
          }
        }
      }
    }
  }
}"""
AUTH_WORDS = ('unauthenticated', 'unauthorized', 'not authenticated', 'invalid api key')


def _int(value):
    """CodexBar's intValue: numbers or numeric strings, 0 for anything else (and for absurd sizes)."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, float) and value == value and abs(value) < 2**53:
        value = int(value)
    elif isinstance(value, str):
        try:
            value = int(value.strip())
        except ValueError:
            return 0
    return value if isinstance(value, int) and abs(value) < 2**53 else 0


def _bool(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    return isinstance(value, str) and value.strip().lower() in ('true', '1', 'yes')


def _grants(user):
    grants = list(user['bonusGrants']) if isinstance(user.get('bonusGrants'), list) else []
    workspaces = user['workspaces'] if isinstance(user.get('workspaces'), list) else []
    for workspace in workspaces:
        info = workspace.get('bonusGrantsInfo') if isinstance(workspace, dict) else None
        if isinstance(info, dict) and isinstance(info.get('grants'), list):
            grants.extend(info['grants'])
    return [grant for grant in grants if isinstance(grant, dict)]


def read(secret, options):
    options = options or {}
    version = 'unknown'         # CodexBar sends the macOS version; the local kernel version is not shared
    headers = {**bearer((secret or '').strip()), 'User-Agent': 'Warp/1.0', 'x-warp-client-id': 'warp-app',
               'x-warp-os-category': 'Linux', 'x-warp-os-name': 'Linux', 'x-warp-os-version': version}
    body = {'query': QUERY, 'operationName': 'GetRequestLimitInfo',
            'variables': {'requestContext': {'clientContext': {},
                                             'osContext': {'category': 'Linux', 'name': 'Linux', 'version': version}}}}
    root = request_json(PROVIDER, 'POST', URL, headers, body)
    if not isinstance(root, dict):
        raise LimitError('http', 'unexpected response')
    errors = root.get('errors')
    if isinstance(errors, list) and errors:
        text = ' '.join(str(error.get('message', '')) if isinstance(error, dict) else str(error) for error in errors).lower()
        if any(word in text for word in AUTH_WORDS):
            raise LimitError('bad_credentials')
        raise LimitError('http', 'graphql error')        # never echo server text: it may quote the request
    data = root.get('data')
    outer = data.get('user') if isinstance(data, dict) else None
    user = outer.get('user') if isinstance(outer, dict) else None
    info = user.get('requestLimitInfo') if isinstance(user, dict) else None
    if not isinstance(info, dict):
        raise LimitError('http', 'unexpected response')

    row = account(PROVIDER, options.get('label') or '', key_parts=(options.get('id'),))
    limit, used = _int(info.get('requestLimit')), _int(info.get('requestsUsedSinceLastRefresh'))
    reset = timestamp(info['nextRefreshTime']) if isinstance(info.get('nextRefreshTime'), str) else None
    if _bool(info.get('isUnlimited')):
        row.note = 'Sınırsız istek.'
    elif limit > 0:
        item = window('Aylık istek', MONTH, reset, used=min(100.0, max(0.0, 100.0 * used / limit)))
        if item is not None:
            row.windows.append(item)
    grants = _grants(user)
    if grants:
        balance(row, 'Ek kredi', max(0, sum(_int(grant.get('requestCreditsRemaining')) for grant in grants)), 'credits')
    if not row.windows and not row.extras.get('balances') and not row.note:
        raise LimitError('http', 'unexpected response')
    return Report([row])


PROVIDER = Provider(
    id='warp', name='Warp', kind='key', hosts=('app.warp.dev',), read=read,
    key_hint='Create an API key (wk-...) in Warp under Settings, Platform, API Keys.',
    verified=False,
    notes='Monthly AI request limit and bonus credits. Uses the GraphQL query the Warp app sends; the client '
          'and OS headers are copied from CodexBar with OS set to Linux.')
