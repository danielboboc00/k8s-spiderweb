#!/usr/bin/env python3
import base64
import concurrent.futures
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from html import unescape
from pathlib import Path

GRAFANA, PROMETHEUS, MAILBOX = 'http://localhost:3000', 'http://localhost:9090', 'http://localhost:8025'
START = time.time()


def kubectl(*arguments):
    return subprocess.run(['kubectl', *arguments], check=True, capture_output=True, text=True).stdout


def ask(url, body=None, **parameters):
    request = urllib.request.Request(url + ('?' + urllib.parse.urlencode(parameters) if parameters else ''))
    if url.startswith(GRAFANA):
        request.add_header('Authorization', LOGIN)
    if body is not None:
        request.data = json.dumps(body).encode()
        request.add_header('Content-Type', 'application/json')
    with urllib.request.urlopen(request, timeout=30) as answer:
        return json.load(answer)


def metric(query):
    return [(r['metric'], float(r['value'][1])) for r in ask(f'{PROMETHEUS}/api/v1/query', query=query)['data']['result']]


def logs(selector, **window):
    answer = ask(f'{GRAFANA}/api/datasources/proxy/uid/loki/loki/api/v1/query_range', query=selector, limit=5000, **window)
    found = {}
    for stream in answer['data']['result']:
        app = stream['stream']['namespace'], stream['stream']['workload']
        found.setdefault(app, []).extend(text for _, text in stream['values'])
    return found


def shown(panel):
    now = int(time.time() * 1000)
    queries = json.loads(json.dumps(panel['targets']).replace('$namespace', 'shop').replace('$app', 'cart').replace('$search', ''))
    body = {'from': str(now - 900000), 'to': str(now), 'queries': [{**q, 'intervalMs': 15000, 'maxDataPoints': 500} for q in queries]}
    found = {}
    for name, answer in ask(f'{GRAFANA}/api/ds/query', body)['results'].items():
        assert not answer.get('error'), f'{panel["title"]}: {answer["error"]}'
        found[name] = [dict(zip([column['name'] for column in frame['schema']['fields']], row))
                       for frame in answer['frames'] for row in zip(*frame['data']['values'])]
    return found


def panels(page):
    return [panel for panel in ask(f'{GRAFANA}/api/dashboards/uid/{page}')['dashboard']['panels'] if 'targets' in panel]


def emails(subject):
    return [ask(f'{MAILBOX}/api/v1/message/{m["ID"]}') for m in ask(f'{MAILBOX}/api/v1/messages')['messages'] if subject in m['Subject']]


def targets():
    """all targets are up"""
    active = ask(f'{PROMETHEUS}/api/v1/targets', state='active')['data']['activeTargets']
    down = [f'{t["scrapePool"]}: {t["health"]} {t["lastError"]}' for t in active if t['health'] != 'up']
    assert not down, down
    pools = {t['scrapePool'].rpartition('/')[0] for t in active}
    monitors = {f'serviceMonitor/{m["metadata"]["namespace"]}/{m["metadata"]["name"]}'
                for m in json.loads(kubectl('get', 'servicemonitors', '-A', '-o', 'json'))['items']}
    assert monitors and monitors <= pools, f'nothing to read behind {monitors - pools}'
    read = {labels['nodename'] for labels, _ in metric('node_uname_info')}
    assert read == NODES, f'of the nodes only {read}'
    return f'{len(active)} targets behind {len(monitors)} monitors, nodes: {len(read)}'


def rules():
    """all rules are healthy"""
    found = [r for g in ask(f'{PROMETHEUS}/api/v1/rules')['data']['groups'] for r in g['rules']]
    bad = [f'{r["name"]}: {r["health"]} {r.get("lastError", "")}' for r in found if r['health'] != 'ok']
    assert not bad, bad[:5]
    assert {'LogsNotArriving', 'KubePodCrashLooping', 'spiderweb:workload:ok'} <= {r['name'] for r in found}, 'some rules did not load'
    return f'{len(found)} rules'


def lines():
    """logs are stored under the workload name"""
    found = logs('{namespace=~"shop|blog"}')
    wanted = {('shop', 'web'): 'GET /products', ('shop', 'cart'): 'added product', ('shop', 'db'): 'checkpoint complete',
              ('shop', 'payments'): 'fatal: the database does not answer', ('shop', 'cleanup'): 'removed 3 old carts',
              ('blog', 'blog'): 'GET /posts'}
    for app, text in wanted.items():
        assert any(text in line for line in found.get(app, [])), f'no "{text}" from {app}, only {sorted(found)}'
    assert found.keys() == wanted.keys(), f'names that should not be there: {found.keys() - wanted.keys()}'
    everything, read = (set(ask(f'{GRAFANA}/api/datasources/proxy/uid/loki/loki/api/v1/label/{label}/values')['data'])
                        for label in ('namespace', 'node'))
    assert {'kube-system', 'monitoring'} <= everything, everything
    assert read == NODES, f'of the nodes only {read}'
    assert time.time() - START > 120, 'too early to say that it keeps coming'
    assert logs('{namespace="shop", workload="web"}', start=int(time.time() - 45) * 10**9), 'nothing new from web in 45 seconds'
    return f'{len(found)} apps, nodes: {len(read)}'


def pages():
    """all panels have data"""
    first = ask(f'{GRAFANA}/api/dashboards/home')['redirectUri'].split('/')[2]
    assert ask(f'{GRAFANA}/api/dashboards/uid/{first}')['dashboard']['title'] == 'Spiderweb', 'Grafana opens with another page'
    asked = 0
    for page in ('spiderweb-home', 'spiderweb-app'):
        for panel in panels(page):
            found = shown(panel)
            for query in panel['targets']:
                assert query.get('hide') or found.get(query['refId']), f'{page}, {panel["title"]}: empty'
                asked += 1
    return f'{asked} queries'


def web():
    """node graph is complete, only payments is red"""
    drawn = shown(next(panel for panel in panels('spiderweb-home') if panel['type'] == 'nodeGraph'))
    points = {point['id']: point for point in drawn['nodes']}
    assert len(points) == len(drawn['nodes']), 'two points have the same id'
    loose = [line['id'] for line in drawn['edges'] if not {line['source'], line['target']} <= points.keys()]
    assert not loose, f'lines to nowhere: {loose}'
    expected = {'shop/web/Deployment/', 'shop/web/website/shop.example.com', 'shop/db/StatefulSet/', 'blog/blog/website/blog.example.com'}
    assert expected <= points.keys(), f'missing: {expected - points.keys()}'
    red = {i for i, point in points.items() if point['color'] == '#e5484d'}
    assert red == {'shop/payments/Deployment/', 'ns/shop', 'cluster'}, f'red: {red}'
    return f'{len(points)} points, {len(drawn["edges"])} lines'


def alert():
    """alert email links to the logs of the crash"""
    found = emails('Problem: Pod is crash looping - shop/payments')
    assert found, 'no email yet'
    mail = found[0]
    assert mail['Subject'].startswith('[test] ') and mail['To'][0]['Address'] == 'you@example.com', mail['Subject']
    link = urllib.parse.urlparse(unescape(re.search(r'href="([^"]*/d/spiderweb-app/[^"]*)"', mail['HTML']).group(1)))
    assert f'{link.scheme}://{link.netloc}' == GRAFANA, link
    ask(f'{GRAFANA}/api/dashboards/uid/{link.path.split("/")[2]}')
    chosen = {name: values[0] for name, values in urllib.parse.parse_qs(link.query).items()}
    selector = f'{{namespace="{chosen["var-namespace"]}", workload=~"{chosen["var-app"]}"}}'
    found = logs(selector, start=chosen['from'] + '000000', end=chosen['to'] + '000000')
    assert list(found) == [('shop', 'payments')], f'the button shows {list(found)}'
    assert any('fatal' in line for line in found['shop', 'payments']), 'the button shows no crash'
    return f'"{mail["Subject"]}"'


def report():
    """weekly report lists the broken app"""
    if not kubectl('-n', 'monitoring', 'get', 'jobs', '-o', 'name', '--ignore-not-found', 'report-now'):
        assert metric('sum_over_time((1 - spiderweb:workload:ok{workload="payments"})[1h:1m]) >= 4'), 'too early to ask for it'
        assert metric('node_uname_info') and metric('increase(spiderweb_log_errors_total{workload="cart"}[1h]) > 1'), 'too early to ask for it'
        kubectl('-n', 'monitoring', 'create', 'job', '--from=cronjob/spiderweb-weekly-report', 'report-now')
    found = emails('[test] Week ')
    assert found, 'no email yet'
    text = found[0]['Text']
    for part in ('Nodes', 'shop/payments: not fully running for', 'shop/payments: restarted', 'Log lines that mention an error', 'shop/cart: ', 'Stored in the week: '):
        assert part in text, f'"{part}" is missing from:\n{text}'
    return f'"{found[0]["Subject"]}"'


def heartbeat():
    """heartbeat is sent"""
    calls = [line for line in logs('{namespace="mailbox", workload="heartbeat"}').get(('mailbox', 'heartbeat'), []) if 'POST: still alive' in line]
    assert len(calls) > 1, f'calls so far: {len(calls)}'
    return f'{len(calls)} calls'


def quiet():
    """no other alerts"""
    # FillingUp alerts need more than a few minutes of data
    others = metric('ALERTS{severity=~"warning|critical", namespace!="shop", alertname!~".+FillingUp"}')
    assert not others, [f'{labels["alertname"]} {labels["alertstate"]}: {labels}' for labels, _ in others]


def follow(thread, minutes):
    name = thread.__doc__
    while True:
        try:
            result = thread()
            print(f'ok   {name}{": " + result if result else ""} ({time.time() - START:.0f} s)', flush=True)
            return True
        except Exception as e:
            if time.time() - START > minutes * 60:
                print(f'FAIL {name}: {type(e).__name__}: {e}', flush=True)
                return False
        time.sleep(5)


if __name__ == '__main__':
    secret = json.loads(kubectl('-n', 'monitoring', 'get', 'secret', os.environ.get('LOGIN_SECRET', 'spiderweb-grafana'), '-o', 'json'))['data']
    LOGIN = 'Basic ' + base64.b64encode(base64.b64decode(secret['admin-user']) + b':' + base64.b64decode(secret['admin-password'])).decode()
    NODES = set(kubectl('get', 'nodes', '-o', 'name').replace('node/', '').split())
    threads = {targets: 5, rules: 5, lines: 6, web: 6, alert: 12, report: 12, pages: 12, heartbeat: 12}
    with concurrent.futures.ThreadPoolExecutor(len(threads)) as pool:
        held = list(pool.map(lambda thread: follow(*thread), threads.items()))
    held.append(follow(quiet, 14))
    for _, used in metric('sum(container_memory_working_set_bytes{metrics_path="/metrics/resource", namespace="monitoring"})'):
        print(f'     All of it uses {used / 1e9:.1f} GB of memory here')
    for name, subject in (('alert', 'Problem: '), ('week', '[test] Week ')):
        for mail in emails(subject)[-1:]:
            Path(f'out/{name}.html').write_text(mail['HTML'])
            Path(f'out/{name}.txt').write_text(f'{mail["Subject"]}\n\n{mail["Text"]}')
    sys.exit(0 if all(held) else 1)
