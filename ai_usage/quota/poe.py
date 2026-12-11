"""Poe API point balance, read with an API key.

Vendor docs https://creator.poe.com/api-reference/getCurrentBalance (read 2026-12-11):
  GET https://api.poe.com/usage/current_balance, "Authorization: Bearer <key>", no parameters.
  200: {"current_point_balance": 295932027}, an integer, "Your current available points" (plan points and
  add-on points together, per the overview). 401 authentication_error for an invalid key.
CodexBar d4cbf1187d37fa947095c7ae920ceca71081dca0, Sources/CodexBarCore/Resources/Plugins/poe.js:
  :4-5,:16    same host and path, bearer key; :28-33,:61 a numeric string is accepted too
  Sources/CodexBarCore/Providers/Poe/PoeProviderDescriptor.swift:11,:22  keys come from poe.com/api/keys
Not ported: the /usage/points_history paging (poe.js:62-106), up to five more requests per read.
"""

from . import Provider, Report, account, balance, bearer, request_json
from ._platforms import finite, obj, unexpected

URL = 'https://api.poe.com/usage/current_balance'


def read(secret, options):
    options = options or {}
    data = obj(request_json(PROVIDER, 'GET', URL, bearer((secret or '').strip())))
    points = finite(data.get('current_point_balance'), strings=True)
    if points is None:
        raise unexpected()
    row = account(PROVIDER, options.get('label') or '', key_parts=(options.get('id'),))
    balance(row, 'Puan bakiyesi', points, 'credits')
    return Report([row])


PROVIDER = Provider(
    id='poe', name='Poe', kind='key', hosts=('api.poe.com',), read=read,
    key_hint='Create an API key at poe.com/api/keys.',
    verified=False,
    notes='Point balance only (plan and add-on points together); no quota windows or history.')
