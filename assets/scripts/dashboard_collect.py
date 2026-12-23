"""Bounded collectors and a single configurable background scheduler."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import importlib.util
import json
import math
import os
from pathlib import Path
import queue
import signal
import subprocess
import sys
import threading
import time
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET

from dashboard_model import HEALTH_CHECKS, REFRESH, SOURCES, read_json
from battery import reading as battery_reading
from service_health import failed_units
from system_settings import lid_status

COMMANDS = {'cpu': ['cpu.sh'], 'ram': ['arch-status.sh', 'ram'],
            'cpu_temperature': ['cpu-temperature.py'], 'gpu': ['gpu.py', '--passive'],
            'network': ['network.sh'], 'vpn': ['vpn.sh'], 'power': ['power.py'],
            'processes': ['processes.py'], 'arch': ['arch-status.sh'],
            'media': ['media.py'], 'system_info': ['system-info.py'],
            'packages': ['arch-status.sh', 'packages'], 'updates': ['arch-status.sh', 'updates'],
            'calendar': ['calendar-sources.py'], 'session': ['idle-control.py', 'status']}


def fetch(url, token='', raw=False):
    parsed = urlparse(url)
    if parsed.scheme not in ('http', 'https') or not parsed.netloc:
        raise ValueError('Configure a valid HTTP or HTTPS URL')
    headers = {'User-Agent': 'PoeDeck/2', 'Accept': 'application/json, application/xml, text/xml, */*'}
    if token: headers['Authorization'] = 'Bearer ' + token
    with urlopen(Request(url, headers=headers), timeout=5) as response:
        payload = response.read(2_000_001)
    if len(payload) > 2_000_000: raise ValueError('Response exceeds 2 MB')
    if raw: return payload
    return json.loads(payload)


def search_weather_locations(query):
    query=query.strip()
    if not 2<=len(query)<=120: raise ValueError('Enter a town or city name (2–120 characters)')
    params=urlencode({'name':query,'count':10,'language':'en','format':'json'})
    data=fetch('https://geocoding-api.open-meteo.com/v1/search?'+params)
    locations=[]
    for item in data.get('results',[])[:10]:
        try:
            latitude,longitude=float(item['latitude']),float(item['longitude'])
            if not (math.isfinite(latitude) and math.isfinite(longitude) and -90<=latitude<=90 and -180<=longitude<=180): continue
            name=str(item.get('name','')).strip()
            if not name: continue
            parts=list(dict.fromkeys(str(item[key]).strip() for key in ('name','admin1','country') if item.get(key)))
            locations.append({'location':', '.join(parts)[:300],'latitude':str(latitude),'longitude':str(longitude)})
        except (KeyError,TypeError,ValueError): continue
    return locations


def feed_items(payload):
    if b'<!DOCTYPE' in payload.upper() or b'<!ENTITY' in payload.upper():
        raise ValueError('Feed contains unsupported XML declarations')
    tree = ET.fromstring(payload)
    items = []
    for item in list(tree.findall('.//item')) + list(tree.findall('{http://www.w3.org/2005/Atom}entry')):
        def text(name):
            node = item.find(name)
            if node is None: node = item.find('{http://www.w3.org/2005/Atom}' + name)
            return ''.join(node.itertext()).strip() if node is not None else ''
        link = text('link')
        node = item.find('{http://www.w3.org/2005/Atom}link')
        if node is not None: link = node.get('href', link)
        if urlparse(link).scheme not in ('http', 'https'): link = ''
        title = text('title')[:400]
        if title: items.append({'title': title, 'url': link})
        if len(items) >= 15: break
    return items


def mounted_shares(payload):
    rows = []
    def visit(items):
        for item in items:
            rows.append({'target': item.get('target', '--'), 'source': item.get('source', '--'),
                         'type': item.get('fstype', '--').upper()})
            visit(item.get('children', []))
    visit(payload.get('filesystems', []))
    return rows


def health_sources(settings):
    checks = set(settings.get('health_checks', HEALTH_CHECKS))
    sources = checks.intersection(('network',))
    if checks.intersection(('disk', 'services')):
        sources.add('health')
    if 'shares' in checks and settings.get('expected_shares'):
        sources.add('shares')
    if 'vpn' in checks and settings.get('expected_vpns'):
        sources.add('vpn')
    if 'battery' in checks:
        sources.add('power')
    return sources


def health_issues(values, expected=(), expected_vpns=(), checks=HEALTH_CHECKS):
    issues = []
    health = values.get('health', {})
    if 'disk' in checks:
        for disk in health.get('disks', []):
            if disk.get('percent', 0) >= 90:
                issues.append({'card': 'system', 'text': f"{disk['path']} disk {disk['percent']}% full"})
    if 'services' in checks:
        for unit in failed_units(health.get('failed', [])):
            issues.append({'card': 'system', 'text': f"Failed {unit['scope']} unit: {unit['unit']}", **unit})
    if 'shares' in checks and 'shares' in values:
        targets = {s.get('target') for s in values['shares'] if isinstance(s, dict)}
        for target in expected:
            if target not in targets:
                issues.append({'card': 'shares', 'target': target, 'text': 'Share disconnected: ' + target})
    network = values.get('network', {})
    if 'network' in checks and network.get('state') == 'Offline':
        issues.append({'card': 'connectivity', 'text': 'Network disconnected'})
    vpn = values.get('vpn', {})
    if 'vpn' in checks and vpn:
        for name in expected_vpns:
            if not vpn.get(name):
                issues.append({'card': 'connectivity', 'vpn': name, 'text': ('Tailscale' if name == 'tailscale' else 'Proton VPN') + ' is disconnected'})
    power = values.get('power', {})
    if 'battery' in checks and power.get('on_battery'):
        try:
            if float(str(power.get('battery', '')).rstrip('%')) < 15:
                issues.append({'card': 'power', 'text': 'Battery below 15%'})
        except ValueError:
            pass
    return issues


def audio_devices(run):
    devices = {}
    try:
        for kind in ('sink', 'source'):
            rows = json.loads(run(['pactl', '--format=json', 'list', kind + 's'], timeout=3))
            options = []
            for row in rows:
                name = row.get('name')
                if not name or (kind == 'source' and (name.endswith('.monitor') or
                        row.get('properties', {}).get('device.class') == 'monitor')):
                    continue
                options.append((name, row.get('description') or name))
            default = run(['pactl', 'get-default-' + kind], timeout=3) if options else ''
            devices[kind] = {'options': options, 'default': default}
    except FileNotFoundError:
        raise RuntimeError('Install pactl (pulseaudio-utils on Debian or Ubuntu, libpulse on Arch).') from None
    except (OSError, ValueError, RuntimeError):
        raise RuntimeError('Check that PulseAudio or pipewire-pulse is running and pactl supports JSON.') from None
    return devices


def select_audio_device(kind, name):
    if kind not in ('sink', 'source') or not name or name.startswith('-'):
        raise ValueError('Invalid audio device.')
    subprocess.run(['pactl', 'set-default-' + kind, name], check=True, capture_output=True, timeout=4)
    current = subprocess.check_output(['pactl', 'get-default-' + kind], text=True, timeout=3).strip()
    if current != name:
        raise RuntimeError('The default audio device did not change.')


class Collectors:
    def __init__(self, root):
        self.root = Path(root)
        self.processes = set()
        self.lock = threading.Lock()
        self.last_network = None
        self.stopped = False
        self.paused = False

    def run(self, argv, timeout=6, allow_empty=False):
        if self.stopped or self.paused: raise RuntimeError('Paused')
        process = subprocess.Popen([str(a) for a in argv], stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, start_new_session=True)
        with self.lock: self.processes.add(process)
        try:
            out, err = process.communicate(timeout=timeout)
            if process.returncode and not allow_empty:
                # Commands may emit sensitive remote details; keep errors concise.
                raise RuntimeError(Path(str(argv[0])).name + ' is unavailable or returned an error')
            return out.decode(errors='replace').strip()
        except subprocess.TimeoutExpired:
            self.kill(process)
            process.communicate()
            raise RuntimeError('Collector timed out') from None
        finally:
            with self.lock: self.processes.discard(process)

    @staticmethod
    def kill(process):
        if process.poll() is None:
            try: os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError: pass

    def cancel(self):
        with self.lock:
            for process in list(self.processes): self.kill(process)

    def collect(self, source, settings):
        if self.stopped or self.paused: raise RuntimeError('Paused')
        if source == 'audio':
            return audio_devices(self.run)
        if source == 'shares':
            try:
                output = self.run(['findmnt', '--kernel', '--list', '--json', '--types',
                                   'cifs,nfs,nfs4,smb3', '--output', 'SOURCE,TARGET,FSTYPE'], allow_empty=True)
                return mounted_shares(json.loads(output)) if output else []
            except FileNotFoundError as exc:
                raise RuntimeError('findmnt is not installed; mounted shares cannot be listed.') from exc
            except (OSError, RuntimeError, ValueError, TypeError, AttributeError) as exc:
                raise RuntimeError('The mounted share list is temporarily unavailable.') from exc
        if source == 'snapshots':
            from snapshots import status
            return status(self.root)
        if source == 'health':
            import shutil
            disks = []
            for path in dict.fromkeys(['/', str(Path.home())]):
                usage = shutil.disk_usage(path)
                disks.append({'path': path, 'percent': round(usage.used/usage.total*100),
                              'free_gib': round(usage.free/2**30, 1)})
            failed = []
            for scope in ([], ['--user']):
                try:
                    out = self.run(['systemctl', *scope, '--failed', '--no-legend', '--plain', '--no-pager', '--full'], timeout=3)
                    failed += [{'unit': line.split()[0], 'scope': 'user' if scope else 'system'}
                               for line in out.splitlines() if line.strip()][:15]
                except (OSError, RuntimeError): pass
            return {'disks': disks, 'failed': failed}
        if source == 'containers':
            output = self.run(['docker', 'ps', '-a', '--format', '{{json .}}'])
            return [json.loads(line) for line in output.splitlines() if line][:50]
        cfg = settings.get('integrations', {}).get(source, {})
        if source == 'projects':
            projects = []
            for folder in dict.fromkeys(line.strip() for line in cfg.get('paths', '').splitlines() if line.strip()):
                if self.stopped or self.paused:
                    break
                path = Path(folder).expanduser()
                project = {'path': str(path), 'name': path.name or str(path)}
                if not path.is_dir():
                    project['status'] = 'Folder unavailable'
                else:
                    try:
                        report = self.run(['git', '--no-optional-locks', '-C', str(path), 'status',
                                           '--porcelain=v1', '--branch'], timeout=2).splitlines()
                        branch = next((line[3:] for line in report if line.startswith('## ')), 'Unknown branch')
                        changes = sum(not line.startswith('## ') for line in report)
                        project['status'] = f"{branch} · {changes} changed" if changes else f"{branch} · Clean"
                    except (OSError, RuntimeError):
                        project['status'] = 'Git status unavailable'
                projects.append(project)
            return projects
        if source == 'weather':
            if cfg.get('latitude', '') == '' or cfg.get('longitude', '') == '':
                return {'configured': False}
            params = urlencode({'latitude': float(cfg['latitude']), 'longitude': float(cfg['longitude']),
                                'current': 'temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m,is_day',
                                'daily': 'temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code',
                                'timezone': 'auto', 'forecast_days': 3})
            return {'configured': True, **fetch('https://api.open-meteo.com/v1/forecast?' + params)}
        if source == 'feeds':
            urls = [u.strip() for u in cfg.get('urls', '').splitlines() if u.strip()]
            rows, errors = [], 0
            for url in urls[:20]:
                if self.stopped or self.paused: break
                try:
                    rows += feed_items(fetch(url, raw=True))
                except (OSError, ValueError, ET.ParseError): errors += 1
            if urls and errors == len(urls): raise RuntimeError('Feeds could not be read')
            return {'configured': bool(urls), 'items': rows[:50], 'errors': errors}
        if source in ('nas', 'remote'):
            if not cfg.get('url'): return {'configured': False}
            endpoint = 'NAS' if source == 'nas' else 'Remote'
            try:
                payload = fetch(cfg['url'], cfg.get('token', ''))
            except OSError as exc:
                raise RuntimeError(f'{endpoint} endpoint is temporarily unavailable.') from exc
            except ValueError as exc:
                raise ValueError(f'{endpoint} endpoint returned invalid data; check the configured URL and service.') from exc
            if not isinstance(payload, dict):
                raise ValueError(f'{endpoint} endpoint must return a JSON object.')
            return {'configured': True, 'data': payload}
        if source == 'session':
            draft = read_json(self.root / 'state/idle-edit.json', {})
            if draft.get('dirty'):
                return {**draft, 'lid': lid_status()}
        args = COMMANDS[source]
        argv = [self.root / 'scripts' / args[0], *args[1:]]
        if args[0].endswith('.py'): argv.insert(0, sys.executable)
        if source == 'calendar':
            if not (self.root / 'scripts/calendar-sources.py').is_file():
                raise RuntimeError('The calendar helper is not installed.')
            argv.extend(['--root', self.root])
            try:
                output = self.run(argv, timeout=11)
            except (OSError, RuntimeError):
                raise RuntimeError('Calendar sources are temporarily unavailable.') from None
        else:
            output = self.run(argv, timeout=95 if source == 'updates' else 8)
        if source in ('packages', 'updates'): return output
        value = json.loads(output)
        if source == 'session':
            value['lid'] = lid_status()
        if source == 'network' and isinstance(value, dict):
            device = value.get('interface', '')
            try:
                path = Path('/sys/class/net') / device / 'statistics'
                now = time.monotonic()
                received, sent = int((path/'rx_bytes').read_text()), int((path/'tx_bytes').read_text())
                if self.last_network and self.last_network[0] == device:
                    _, stamp, rx, tx = self.last_network
                    elapsed = max(.1, now-stamp)
                    value.update(rx_bps=max(0,received-rx)/elapsed, tx_bps=max(0,sent-tx)/elapsed)
                self.last_network = (device, now, received, sent)
            except (OSError, ValueError): pass
        return value


BATTERY_RETURN_DELAY = 1.0
GRAPH_SOURCES = ('cpu', 'cpu_temperature', 'ram', 'network', 'power')
REMOTE_SOURCES = frozenset(('weather', 'feeds', 'nas', 'remote'))


class Engine:
    def __init__(self, root, settings, publish):
        self.root, self.settings, self.publish = Path(root), deepcopy(settings), publish
        self.collectors = Collectors(root)
        self.queue = queue.SimpleQueue()
        self.stop_event = threading.Event()
        self.thread = None
        self.visible = True
        self.on_battery = False
        self.due, self.running, self.samples = {}, {}, {}
        self.paused = False
        self.visibility_override = None

    def configure(self, settings):
        self.queue.put(('settings', deepcopy(settings)))

    def request(self, source):
        self.queue.put(('refresh', source))

    def start(self):
        self.thread = threading.Thread(target=self.loop, name='poedeck-collectors', daemon=True)
        self.thread.start()

    def close(self):
        self.stop_event.set()
        self.collectors.stopped = True
        self.collectors.cancel()
        if self.thread: self.thread.join(timeout=10)

    def loop(self):
        pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix='poedeck-read')
        media_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='poedeck-media')
        # Waiting for offline servers must not exhaust the workers serving local cards.
        remote_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix='poedeck-remote')
        next_gate = 0
        resume_after = 0
        interrupted = set()
        try:
            while not self.stop_event.is_set():
                now = time.monotonic()
                while not self.queue.empty():
                    kind, value = self.queue.get()
                    if kind == 'settings':
                        self.settings = value
                        self.due.clear()
                    else: self.due[value] = 0
                was_visible = self.visible
                gate_due = now >= next_gate
                if gate_due:
                    try:
                        self.on_battery = battery_reading(with_estimate=False).get('on_battery', False)
                        spec = importlib.util.spec_from_file_location('poedeck_workspace', self.root / 'scripts/workspace.py')
                        workspace = importlib.util.module_from_spec(spec)
                        spec.loader.exec_module(workspace)
                        reading = workspace.query(self.root)
                        if reading is not None: self.visible = reading
                    except (OSError, ValueError, AttributeError, ImportError): pass
                    next_gate = now+2
                if self.visibility_override is not None:
                    self.visible = self.visibility_override
                if gate_due:
                    self.publish({'_gate': {'visible': self.visible, 'on_battery': self.on_battery}})
                if self.on_battery and self.visible and not was_visible:
                    resume_after = time.monotonic() + BATTERY_RETURN_DELAY
                elif not self.on_battery or not self.visible:
                    resume_after = 0
                paused = (self.root / 'disabled').exists() or (
                    self.on_battery and (not self.visible or time.monotonic() < resume_after))
                if paused != self.paused:
                    self.paused = paused
                    self.collectors.paused = paused
                    if paused:
                        interrupted.update(self.running)
                        self.collectors.cancel()
                        for future in self.running.values():
                            future.cancel()
                    else:
                        # Refresh all enabled sources after collection resumes.
                        self.due.clear()
                state = self.root / 'state'
                state.mkdir(parents=True, exist_ok=True)
                for filename, content in [('home-visible', self.visible), ('refresh-paused', paused), ('on-battery', self.on_battery)]:
                    path = state / filename
                    text = str(bool(content)).lower()
                    try:
                        if not path.exists() or path.read_text() != text: path.write_text(text)
                    except OSError: pass
                completed = {}
                for source, future in list(self.running.items()):
                    if not future.done(): continue
                    del self.running[source]
                    if source in interrupted:
                        interrupted.remove(source)
                        continue
                    try:
                        value = future.result()
                        self.samples[source] = {'value': value, 'updated': time.time(), 'error': ''}
                    except Exception as exc:
                        old = self.samples.get(source, {'value': None, 'updated': 0})
                        message = str(exc) if isinstance(exc, RuntimeError) else 'Unable to read this source'
                        self.samples[source] = {**old, 'error': message}
                    completed[source] = deepcopy(self.samples[source])
                if completed and not paused: self.publish(completed)
                if not paused:
                    profile = self.settings['profiles'][self.settings['active_profile']]
                    enabled = health_sources(self.settings)
                    if 'system' in profile['visible']:
                        enabled.add('health')
                    for card in profile['visible']: enabled.update(SOURCES.get(card, ()))
                    # Source/profile information is also needed for battery awareness.
                    enabled.add('power')
                    refresh = self.settings.get('deck_preferences', profile)['refresh']
                    # Let local graph samples start before slower card jobs occupy the pool.
                    ordered = [source for source in GRAPH_SOURCES if source in enabled]
                    ordered.extend(sorted(enabled.difference(GRAPH_SOURCES)))
                    for source in ordered:
                        if source not in self.running and now >= self.due.get(source, 0):
                            seconds = refresh.get(source, REFRESH[source])
                            executor = (media_pool if source == 'media' else
                                        remote_pool if source in REMOTE_SOURCES else pool)
                            self.running[source] = executor.submit(self.collectors.collect, source, deepcopy(self.settings))
                            self.due[source] = now+seconds
                self.stop_event.wait(.15)
        finally:
            self.collectors.cancel()
            pool.shutdown(wait=True, cancel_futures=True)
            media_pool.shutdown(wait=True, cancel_futures=True)
            remote_pool.shutdown(wait=False, cancel_futures=True)
