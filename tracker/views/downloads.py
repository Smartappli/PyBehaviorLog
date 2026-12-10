"""Write observation data to downloadable text and spreadsheet formats."""

import csv
from itertools import chain

from django.http import JsonResponse

from .constants import JSON_CONTENT_TYPE


def spreadsheet_value(value):
    """Keep numeric cells numeric and quote text that a spreadsheet could evaluate."""
    if isinstance(value, str) and (
        value.lstrip().startswith(('=', '+', '-', '@', '\uff1d', '\uff0b', '\uff0d', '\uff20'))
        or value.startswith(('\t', '\r', '\n'))
    ):
        return "'" + value
    return value


def write_delimited(response, headers, rows, *, delimiter=','):
    """Apply the same quoting policy to every header and data cell."""
    writer = csv.writer(response, delimiter=delimiter)
    writer.writerows(map(spreadsheet_value, row) for row in chain((headers,), rows))


def json_download(payload):
    """Keep exchange documents indented and preserve their Unicode labels."""
    response = JsonResponse(
        payload,
        json_dumps_params={'indent': 2, 'ensure_ascii': False},
    )
    response.headers['Content-Type'] = JSON_CONTENT_TYPE
    return response
