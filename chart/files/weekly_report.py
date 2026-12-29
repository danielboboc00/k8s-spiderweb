#!/usr/bin/env python3
"""Sends the weekly report by email. With --print it writes the HTML to stdout instead."""
import datetime
import json
import os
import re
import smtplib
import ssl
import sys
import time
import urllib.parse
import urllib.request
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr
from html import escape, unescape

PROMETHEUS = os.environ.get('PROMETHEUS', 'http://localhost:9090')
GRAFANA = os.environ.get('GRAFANA', 'http://localhost:3000')
PASSWORD_FILE = '/secret/smtp-password'
DAY = 86400

NODES = 'job="node-exporter"'
DISK = (f'max by (instance) ((1 - node_filesystem_avail_bytes{{{NODES},fstype!~"tmpfs|ramfs"}} / node_filesystem_size_bytes)'
        ' and node_filesystem_size_bytes > 5e9 unless node_filesystem_readonly == 1)')
PROBLEM = 'severity=~"warning|critical"'


def ask(path, **parameters):
    url = f'{PROMETHEUS}/api/v1/{path}?{urllib.parse.urlencode(parameters)}'
    with urllib.request.urlopen(url, timeout=60) as answer:
        return json.load(answer)['data']


def rows(expression):
    return [(r['metric'], float(r['value'][1])) for r in ask('query', query=expression)['result']]


def by(names, expression):
    key = (lambda labels: labels.get(names, '')) if isinstance(names, str) else (lambda labels: tuple(labels.get(n, '') for n in names))
    return {key(labels): value for labels, value in rows(expression)}


def number(expression):
    found = rows(expression)
    return found[0][1] if found else None


def about(labels):
    app = next((labels[n] for n in ('deployment', 'statefulset', 'daemonset', 'job_name', 'persistentvolumeclaim') if labels.get(n)), '')
    if not app and labels.get('container') != 'kube-state-metrics':
        app = re.sub(r'(-[4-9bcdf]{6,10})?-[0-9a-z]{5}$|-[0-9]+$', '', labels.get('pod', ''))
    if labels.get('namespace'):
        return labels['namespace'] + (f'/{app}' if app else '')
    return labels.get('node') or labels.get('instance') or ''


def gather():
    cpu, memory = f'instance:node_cpu_utilisation:rate5m{{{NODES}}}', f'instance:node_memory_utilisation:ratio{{{NODES}}}'
    app, per_app = ('namespace', 'workload'), 'sum by (namespace, workload)'
    f = {
        # less than 7 on a new install
        'days': min(7.0, (number('time() - min(prometheus_tsdb_lowest_timestamp_seconds)') or 0) / DAY),
        'nodes': by('instance', f'node_uname_info{{{NODES}}}').keys(),
        'names': {labels['instance']: labels['nodename'] for labels, _ in rows(f'node_uname_info{{{NODES}}}')},
        'cpu': by('instance', f'avg_over_time({cpu}[7d])'), 'cpu_peak': by('instance', f'max_over_time({cpu}[7d])'),
        'memory': by('instance', f'avg_over_time({memory}[7d])'), 'memory_peak': by('instance', f'max_over_time({memory}[7d])'),
        'disk': by('instance', DISK), 'up': by('instance', f'time() - node_boot_time_seconds{{{NODES}}}'),
        'apps': number('count(spiderweb:workload:ok)') or 0,
        'down': by(app, f'{per_app} (sum_over_time((1 - spiderweb:workload:ok)[7d:1m])) >= 3'),
        'restarts': by(('namespace', 'container'), 'round(sum by (namespace, container) (increase(kube_pod_container_status_restarts_total[7d]))) > 0'),
        'out_of_memory': by(('namespace', 'container'), 'max by (namespace, container) (max_over_time(kube_pod_container_status_last_terminated_reason{reason="OOMKilled"}[7d])) > 0'),
        'errors': by(app, f'{per_app} (increase(spiderweb_log_errors_total[7d])) >= 1'),
        'errors_before': by(app, f'{per_app} (increase(spiderweb_log_errors_total[7d] offset 7d))'),
        'lines': number('sum(increase(loki_write_sent_entries_total[7d]))'),
        'volumes': by(('namespace', 'persistentvolumeclaim'), 'max by (namespace, persistentvolumeclaim) (kubelet_volume_stats_used_bytes / kubelet_volume_stats_capacity_bytes)'),
        'certificates': by(('namespace', 'name'), 'min by (namespace, name) (certmanager_certificate_expiration_timestamp_seconds) - time()'),
    }
    firing = [a for a in ask('alerts')['alerts'] if a['state'] == 'firing' and a['labels'].get('severity') in ('warning', 'critical')]
    f['open'] = sorted({line((a['annotations'].get('summary') or a['labels']['alertname']).strip().rstrip('.'), about(a['labels'])) for a in firing})
    f['alerts'] = {}
    # one sample per minute
    for labels, minutes in rows(f'count_over_time(ALERTS{{alertstate="firing",{PROBLEM}}}[7d:1m])'):
        key = line(labels['alertname'], about(labels))
        f['alerts'][key] = max(f['alerts'].get(key, 0), minutes * 60)
    return f


def line(what, where):
    return f'{where}: {what}' if where else what


def plural(n, word):
    return f'{n:,.0f} {word}' + ('' if round(n) == 1 else 's')


def duration(seconds):
    for size, word in ((DAY, 'day'), (3600, 'hour'), (60, 'minute')):
        if seconds >= 2 * size or word == 'minute':
            return plural(max(1, int(seconds / size)), word)


def period(f):
    last = datetime.date.today()
    first = last - datetime.timedelta(days=max(1, round(f['days'])))
    return f'{first.day}–{last.day} {last:%b}' if first.month == last.month else f'{first.day} {first:%b} – {last.day} {last:%b}'


def subject(f):
    if f['open']:
        state = plural(len(f['open']), 'problem') + ' still open'
    elif f['alerts']:
        state = f'all fine now, {plural(len(f["alerts"]), "alert")} in the week'
    else:
        state = 'all fine'
    return f'{os.environ.get("SUBJECT_PREFIX", "")}Week {period(f)}: {state}'


GREEN, RED, PLAIN, BLUE, GREY = '#2e9e5b', '#d64541', '#c4c4c4', '#2f6fde', '#777'


def card(colour, title, *parts):
    return (f'<div style="max-width:640px;background:#fff;border-left:6px solid {colour};padding:12px 16px;margin:0 0 12px">'
            f'<div style="font-size:16px;font-weight:bold">{escape(title)}</div>{"".join(p for p in parts if p)}</div>\n')


def bullets(items, most=8):
    more = [f'and {len(items) - most} more'] if len(items) > most else []
    return '<ul style="margin:8px 0 0;padding-left:20px">' + ''.join(f'<li>{escape(i)}</li>' for i in items[:most] + more) + '</ul>' if items else ''


def small(text):
    return f'<p style="margin:8px 0 0;font-size:12px;color:{GREY}">{escape(text)}</p>' if text else ''


def nodes(f, most=10):
    def percent(value, peak=None):
        if value is None:
            return '–'
        return f'{100 * value:.0f}%' + (f' <span style="color:{GREY}">peak {100 * peak:.0f}%</span>' if peak is not None else '')
    order = sorted(f['nodes'], key=lambda n: -max(f['cpu'].get(n, 0), f['memory'].get(n, 0)))
    head = ''.join(f'<td style="padding:4px 14px 4px 0;color:{GREY}">{h}</td>' for h in ('', 'Processor', 'Memory', 'Fullest disk', 'Running for'))
    lines = []
    for n in order[:most]:
        cells = [f'<b>{escape(f["names"].get(n, n))}</b>', percent(f['cpu'].get(n), f['cpu_peak'].get(n)), percent(f['memory'].get(n), f['memory_peak'].get(n)),
                 percent(f['disk'].get(n)), duration(f['up'][n]) if n in f['up'] else '–']
        lines.append(f'<td style="padding:4px 14px 4px 0">{cells[0]}</td>' + ''.join(f'<td style="padding:4px 14px 4px 0;white-space:nowrap">{c}</td>' for c in cells[1:]))
    table = '<table style="border-collapse:collapse;margin-top:6px;font-size:14px"><tr>' + '</tr><tr>'.join([head] + lines) + '</tr></table>'
    return table + small(f'and {len(order) - most} quieter nodes' if len(order) > most else '')


def apps(f):
    items = [f'{ns}/{name}: not fully running for {duration(minutes * 60)}' for (ns, name), minutes in sorted(f['down'].items(), key=lambda x: -x[1])]
    for (ns, name), n in sorted(f['restarts'].items(), key=lambda x: -x[1]):
        items.append(f'{ns}/{name}: restarted {"once" if n == 1 else plural(n, "time")}' + (', ran out of memory' if (ns, name) in f['out_of_memory'] else ''))
    return bullets(items) or small(f'All {f["apps"]:.0f} ran without a restart.')


def errors(f):
    if f['lines'] is None:
        return small('No logs have been stored.')
    items = []
    for app, n in sorted(f['errors'].items(), key=lambda x: -x[1])[:5]:
        before = f['errors_before'].get(app)
        items.append(f'{"/".join(app)}: {n:,.0f}' + (f' (the week before: {before:,.0f})' if before is not None else ''))
    return (bullets(items) or small('No line mentioned an error.')) + small(f'Stored in the week: {f["lines"]:,.0f} lines.')


def storage(f):
    items = [f'{ns}/{claim}: {100 * used:.0f}% full' for (ns, claim), used in sorted(f['volumes'].items(), key=lambda x: -x[1])[:3]]
    soon = sorted(f['certificates'].items(), key=lambda x: x[1])[:1]
    return bullets(items + [f'First certificate to end: {"/".join(name)}, in {duration(max(60, left))}' for name, left in soon])


def html(f):
    listed = [f'{name}, for {duration(s)}' for name, s in sorted(f['alerts'].items(), key=lambda x: -x[1])]
    listed = small('Alerts in the week:') + bullets(listed) if listed else ''
    if f['open']:
        out = card(RED, f'{plural(len(f["open"]), "problem")} still open', bullets(f['open']), listed)
    else:
        out = card(GREEN, 'All fine' + (' now' if listed else ''), listed or '<p style="margin:8px 0 0">No alert in the week.</p>')
    out += card(PLAIN, 'Nodes', nodes(f))
    out += card(PLAIN, 'Apps', apps(f))
    out += card(PLAIN, 'Log lines that mention an error', errors(f))
    kept = storage(f)
    out += card(PLAIN, 'Volumes and certificates', kept) if kept else ''
    young = f' The first data is {duration(f["days"] * DAY)} old.' if f['days'] < 6.5 else ''
    button = f'display:inline-block;background:{BLUE};color:#fff;text-decoration:none;padding:7px 14px;border-radius:4px'
    return ('<!DOCTYPE html>\n<html><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width"></head>\n'
            '<body style="margin:0;padding:16px;background:#f2f2f2;font-family:Arial,Helvetica,sans-serif;font-size:14px;line-height:1.5;color:#222">\n'
            f'{out}<p style="margin:0 0 12px"><a href="{escape(GRAFANA)}/d/spiderweb-home/spiderweb?from=now-7d&amp;to=now" style="{button}">See the week in Grafana</a></p>\n'
            f'<p style="max-width:640px;font-size:12px;color:{GREY}">The 7 days until now, sent once a week by k8s-spiderweb.{young}</p>\n</body></html>\n')


def plain(page):
    page = re.sub(r'\s*\n', '', page.partition('<body')[2].partition('>')[2])
    page = re.sub(r'</(tr|li|p|div)>|<br>|<ul[^>]*>', '\n', page.replace('</td>', '   '))
    return re.sub(r'\n\s*\n+', '\n', unescape(re.sub(r'<[^>]+>', '', page))).strip() + '\n'


def message(f):
    m = EmailMessage()
    m['Subject'], m['From'], m['To'] = subject(f), os.environ['MAIL_FROM'], os.environ['MAIL_TO']
    m['Date'], m['Message-ID'] = formatdate(), make_msgid(domain=parseaddr(os.environ['MAIL_FROM'])[1].partition('@')[2] or None)
    page = html(f)
    m.set_content(plain(page))
    m.add_alternative(page, subtype='html')
    return m


def send(m):
    host, _, port = os.environ['MAIL_SERVER'].rpartition(':')
    tls, username = os.environ.get('MAIL_TLS', 'yes'), os.environ.get('MAIL_USERNAME')
    trust = ssl.create_default_context()
    if tls == 'unverified':
        trust.check_hostname, trust.verify_mode = False, ssl.CERT_NONE
    # 465 is implicit TLS, everything else STARTTLS
    direct = port == '465' and tls != 'no'
    with (smtplib.SMTP_SSL(host, int(port), timeout=60, context=trust) if direct else smtplib.SMTP(host, int(port), timeout=60)) as server:
        if tls != 'no' and not direct:
            server.starttls(context=trust)
        if username:
            with open(PASSWORD_FILE) as password:
                server.login(username, password.read().strip())
        server.send_message(m)


def patiently(what, *arguments):
    for wait in (30, 60, 180, 330, None):
        try:
            return what(*arguments)
        except (OSError, smtplib.SMTPException) as e:
            if wait is None:
                raise
            print(f'{what.__name__}: {e!r}, trying again in {wait} s', flush=True)
            time.sleep(wait)


if __name__ == '__main__':
    facts = patiently(gather)
    if '--print' in sys.argv:
        print(html(facts))
        print(subject(facts), file=sys.stderr)
    else:
        patiently(send, message(facts))
        print('sent:', subject(facts))
