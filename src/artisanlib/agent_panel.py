#
# ABOUT
# In-app agent panel: chat with a language model about the roast in progress, past roasts and tastings, with quick
# prompts for the touch screen. The agent is whichever model the operator plugs in, with their own API key:
#
#   Anthropic            the Claude API, through its SDK (model claude-opus-5-5 unless another is set; adaptive
#                        thinking, explicit effort, server-side refusal fallbacks). Requires the 'anthropic' package.
#   OpenAI-compatible    any service or local server that speaks the OpenAI chat completions API with tool calling,
#                        at the address and with the model the operator gives.
#
# Either way the agent gets the same tools as the MCP server (artisanlib/roast_tools.py): it can read the roast, the
# history, the plans and the reviews, and add notes, tastings and lessons, but cannot change fan, drum, heat or marks,
# nor a plan's targets.
#
# Where a key goes. A key is stored in the Windows Credential Manager (keyring) under the address it was entered
# for, and is only ever sent to that address: the Anthropic connection always talks to https://api.anthropic.com,
# an OpenAI-compatible one to the address set, which must be https (http only for a server on this computer), and a
# redirect to another address is refused rather than followed. Nothing is taken from the environment for another
# address than Anthropic's (ANTHROPIC_API_KEY).
#
# Requests run on a worker thread. Settings: QSettings group 'Assistant' (agentProvider, agentUrl, agentModel, effort).

# LICENSE
# This program or module is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as
# published by the Free Software Foundation, either version 3 of the
# License, or (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

import os
import json
import logging
import threading
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Final, Any, NamedTuple, TYPE_CHECKING, cast, override
from urllib.parse import urlsplit

from PyQt6.QtCore import Qt, QObject, QSettings, QUrl, pyqtSignal
from PyQt6.QtGui import QAction, QCloseEvent
from PyQt6.QtWidgets import (QApplication, QDialog, QLabel, QPushButton, QVBoxLayout, QHBoxLayout, QGridLayout,
    QLineEdit, QTextBrowser, QWidget, QButtonGroup)

from artisanlib.roast_tools import RoastTools, INSTRUCTIONS, DESCRIPTIONS
from artisanlib.util import application_settings_profile

if TYPE_CHECKING:
    from artisanlib.main import ApplicationWindow # pylint: disable=unused-import
    from artisanlib.roast_assist import RoastAssist # pylint: disable=unused-import

_log: Final[logging.Logger] = logging.getLogger(__name__)

MODEL: Final[str] = 'claude-opus-5-5' # the Anthropic connection's model unless another is set
MAX_TOKENS: Final[int] = 16000
FALLBACK_BETA: Final[str] = 'server-side-fallback-2026-07-01' # for fallbacks='default'
KEYRING_SERVICE: Final[str] = 'artisan-agent' # one entry per address: the user name is the address the key is for
LEGACY_KEYRING: Final[tuple[str, str]] = ('artisan-claude', 'anthropic-api-key') # where the Anthropic key was kept before
# the only place the Anthropic connection sends its key to. The SDK would take another address from the environment
# (ANTHROPIC_BASE_URL), and a stray variable would then send the stored key there; only the end-to-end test's profile,
# which has a test key and a stand-in for the API, may set one
API_URL: Final[str] = 'https://api.anthropic.com'
LOCAL_HOSTS: Final[frozenset[str]] = frozenset({'localhost', '127.0.0.1', '::1'})
MAX_ROUNDS: Final[int] = 12 # requests in one answer (each round of tool calls is one)
REQUEST_TIMEOUT: Final[float] = 180.0 # seconds for one request to an OpenAI-compatible endpoint
MAX_REPLY_BYTES: Final[int] = 4_000_000

# the kinds of connection: its name in the settings, the address and model it starts with, what its key looks like
PROVIDERS: Final[dict[str, dict[str, str]]] = {
    'anthropic': {'label': 'Anthropic', 'url': API_URL, 'model': MODEL, 'key': 'sk-ant-…',
        'help': 'Claude, with a key from console.anthropic.com (Settings → API keys). Always talks to api.anthropic.com.'},
    'openai': {'label': 'OpenAI-compatible', 'url': 'https://api.openai.com/v1', 'model': '', 'key': 'the key for this address',
        'help': 'Any service or local server with the OpenAI chat completions API and tool calling: give its base address '
            '(as a rule ending in /v1) and a model it serves. A server on this computer may need no key.'},
}

SYSTEM: Final[str] = INSTRUCTIONS + """

You are in a panel inside Artisan, on the roaster's touch screen. The operator wants to roast by numbers rather than by
feel, and to learn: say what to watch and why, with the numbers (BT, rate of rise, times, development ratio) that
back it. Keep answers short (a few lines during a roast), plain text or simple markdown lists, no tables. Look at the
data with the tools before answering; don't guess readings."""

# (button label, prompt, effort)
QUICK_PROMPTS: Final[list[tuple[str, str, str]]] = [
    ("How's it going?", 'How is the roast going? Compare with the background and matched roasts.', 'medium'),
    ('What next?', 'What should I watch for next, and when? Give me the numbers.', 'medium'),
    ('Debrief', 'Debrief the last roast against the plan of its bean (get_bean_plan) and the matched roasts and tastings: '
        'what went well, what to change next time, and why. Then keep the conclusion with add_lesson.', 'high'),
    ('Dial in', 'Help me dial in my grind for the most recent roast I tasted, from the tasting log: what to change and '
        'whether the roast itself is the problem.', 'high'),
]

# the tools as an OpenAI-compatible endpoint is told of them: what the panel says while one runs, its parameters as
# JSON schema properties and the required ones (the Anthropic SDK reads the same from the functions in tool_functions)
TOOL_PARAMS: Final[dict[str, tuple[str, dict[str, dict[str, Any]], list[str]]]] = {
    'get_live_roast': ('reading the live roast…', {}, []),
    'get_roast_curve': ('reading the roast curve…', {
        'step_s': {'type': 'number', 'description': 'Seconds between rows, at least 2.'}}, []),
    'list_roasts': ('looking up past roasts…', {
        'bean': {'type': 'string', 'description': 'Part of the bean name, case-insensitive; empty for all.'},
        'min_weight_g': {'type': 'number', 'description': 'Smallest green weight in grams; 0 for no limit.'},
        'max_weight_g': {'type': 'number', 'description': 'Largest green weight in grams; 0 for no limit.'},
        'limit': {'type': 'integer', 'description': 'How many roasts at most.'}}, []),
    'get_roast': ('reading a past roast…', {
        'name': {'type': 'string', 'description': "The roast's name or batch number."},
        'step_s': {'type': 'number', 'description': 'Seconds between curve rows, at least 2.'}}, ['name']),
    'compare_with_history': ('comparing with matched roasts…', {}, []),
    'list_tastings': ('reading the tasting log…', {
        'roast': {'type': 'string', 'description': 'A roast name or batch number; empty for all.'},
        'bean': {'type': 'string', 'description': 'Part of the bean name; empty for all.'},
        'method': {'type': 'string', 'description': 'A brew method; empty for all.'},
        'limit': {'type': 'integer', 'description': 'How many tastings at most.'}}, []),
    'add_tasting': ('saving the tasting…', {
        'roast': {'type': 'string', 'description': "The roast's name or batch number."},
        'method': {'type': 'string', 'description': 'The brew method.'},
        'score': {'type': 'integer', 'description': '1 to 5; 0 if not given.'},
        'development': {'type': 'string', 'description': 'under, right or over; empty if not given.'},
        'grinder': {'type': 'string', 'description': 'The grinder.'},
        'grind': {'type': 'string', 'description': 'The grind setting as shown on the grinder.'},
        'dose_g': {'type': 'number', 'description': 'Coffee dose in grams.'},
        'yield_g': {'type': 'number', 'description': 'Beverage yield in grams.'},
        'time_s': {'type': 'number', 'description': 'Brew or shot time in seconds.'},
        'descriptors': {'type': 'array', 'items': {'type': 'string'}, 'description': 'Taste descriptors.'},
        'notes': {'type': 'string', 'description': 'Anything else the operator said.'}}, ['roast', 'method']),
    'add_roast_note': ('adding a note…', {
        'text': {'type': 'string', 'description': 'The note.'}}, ['text']),
    'get_bean_plan': ('reading the plan for the bean…', {
        'bean': {'type': 'string', 'description': 'The bean; empty for the bean on the roaster.'}}, []),
    'add_lesson': ('keeping the lesson with the plan…', {
        'text': {'type': 'string', 'description': 'What happened and what to do differently next time.'},
        'bean': {'type': 'string', 'description': 'The bean; empty for the bean on the roaster.'}}, ['text']),
    'list_reviews': ('looking up the reviews…', {}, []),
    'get_review': ('reading a review…', {
        'name': {'type': 'string', 'description': "The review's name or the roast's batch number."}}, ['name']),
}


class AgentConfig(NamedTuple):
    """Which agent the panel talks to. No key in here: it is looked up for the address when a request is made."""
    provider:str # a key of PROVIDERS
    url:str # the base address requests go to
    model:str # '' if none is set yet


class AgentError(Exception):
    """A request to an OpenAI-compatible endpoint that did not work out, worded for the operator."""


def origin(url:str) -> str:
    """scheme://host[:port] of an address: what a stored key is for."""
    parts = urlsplit(url)
    return f'{parts.scheme}://{parts.netloc}'.lower()


def host(url:str) -> str:
    return urlsplit(url).hostname or ''


def is_local(url:str) -> bool:
    return host(url) in LOCAL_HOSTS


def url_problem(url:str) -> str:
    """Why an address will not do as an agent's, '' if it will."""
    try:
        parts = urlsplit(url)
        name = parts.hostname
    except ValueError:
        return 'That is not an address.'
    if parts.scheme not in {'https', 'http'} or not name:
        return 'Give the full address, starting with https://'
    if parts.username or parts.password:
        return 'Leave user names and passwords out of the address: the key goes in its own field.'
    if parts.query or parts.fragment:
        return 'Give the base address only, without ? or #.'
    if parts.scheme == 'http' and name not in LOCAL_HOSTS:
        return 'Use https://. With http:// the key would travel unencrypted; that is only for a server on this computer.'
    return ''


def load_config() -> AgentConfig:
    if application_settings_profile == 'E2E': # the end-to-end test's stand-in for the Claude API
        test_url = os.environ.get('ANTHROPIC_BASE_URL', '').strip()
        if test_url:
            return AgentConfig('anthropic', test_url, MODEL)
    settings = QSettings()
    provider = str(settings.value('Assistant/agentProvider', 'anthropic', type=str) or 'anthropic')
    if provider not in PROVIDERS:
        provider = 'anthropic'
    model = str(settings.value('Assistant/agentModel', '', type=str) or '').strip() or PROVIDERS[provider]['model']
    if provider == 'anthropic':
        return AgentConfig(provider, API_URL, model)
    url = str(settings.value('Assistant/agentUrl', '', type=str) or '').strip().rstrip('/') or PROVIDERS[provider]['url']
    if url_problem(url): # settings edited by hand: never send a key to an address that would not have been accepted
        url = PROVIDERS[provider]['url']
    return AgentConfig(provider, url, model)


def load_key(config:AgentConfig) -> tuple[str, str]:
    """The API key for the agent's address and where it came from; ('', '') if there is none."""
    official = origin(config.url) == origin(API_URL)
    if config.provider == 'anthropic' and (official or application_settings_profile == 'E2E'):
        env = os.environ.get('ANTHROPIC_API_KEY', '').strip()
        if env:
            return env, 'ANTHROPIC_API_KEY'
    try:
        import keyring
        stored = keyring.get_password(KEYRING_SERVICE, origin(config.url))
        if not stored and official:
            stored = keyring.get_password(*LEGACY_KEYRING)
        if stored:
            return stored, 'Credential Manager'
    except Exception as e: # pylint: disable=broad-except
        _log.debug(e)
    return '', ''


def key_source(config:AgentConfig) -> str:
    """Where the API key comes from, '' if there is none. The GUI only ever asks this: the key itself is loaded on
    the worker thread, so it is never a local of a GUI function (Artisan's error handler logs those on a crash)."""
    return load_key(config)[1]


def config_problem(config:AgentConfig) -> str:
    """What is missing before the agent can be asked, '' if nothing."""
    if not config.model:
        return 'No model set yet: tap “Agent settings”.'
    if not key_source(config) and not is_local(config.url):
        return f'No API key for {host(config.url)} yet: tap “Agent settings”.'
    return ''


def preload_sdk() -> None:
    try:
        import anthropic # noqa: F401 # pylint: disable=import-error,unused-import
    except ImportError:
        pass


# ---- an OpenAI-compatible endpoint, over plain HTTPS

class NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is not followed: the request carries the key, and the key is for the address it was sent to."""

    @override
    def redirect_request(self, req:Any, fp:Any, code:Any, msg:Any, headers:Any, newurl:Any) -> None: # pylint: disable=unused-argument
        return None


def error_text(raw:bytes) -> str:
    """What an error reply says, as one short line."""
    text = raw.decode('utf-8', 'replace')
    try:
        data = json.loads(text)
        error = data.get('error') if isinstance(data, dict) else None
        if isinstance(error, dict) and error.get('message'):
            text = str(error['message'])
        elif isinstance(error, str):
            text = error
    except ValueError:
        pass
    return ' '.join(text.split())[:300]


def http_problem(code:int, detail:str) -> str:
    if code in {401, 403}:
        return 'The API key was not accepted. Tap “Agent settings” to change it.'
    if code == 404:
        return f'Not found: check the address and the model name in “Agent settings”. {detail}'.strip()
    if code == 429:
        return 'Rate limited by the endpoint: try again in a minute.'
    if 300 <= code < 400:
        return 'The endpoint sent the request on to another address, which is not followed: give its final address.'
    return f'Error {code} from the endpoint: {detail}'.strip()


def post_json(url:str, key:str, body:dict[str, Any], timeout:float = REQUEST_TIMEOUT) -> dict[str, Any]:
    """POSTs body as JSON to url, with the key as bearer token if there is one, and returns the JSON object answered."""
    headers = {'Content-Type': 'application/json', 'Accept': 'application/json'}
    if key:
        headers['Authorization'] = f'Bearer {key}'
    request = urllib.request.Request(url, data=json.dumps(body).encode('utf-8'), headers=headers, method='POST')
    try:
        with urllib.request.build_opener(NoRedirect()).open(request, timeout=timeout) as response:
            raw = response.read(MAX_REPLY_BYTES + 1)
    except urllib.error.HTTPError as e:
        try:
            detail = error_text(e.read(4000))
        except Exception: # pylint: disable=broad-except
            detail = ''
        raise AgentError(http_problem(e.code, detail)) from None
    except OSError as e: # no connection, a refused one, a timeout (URLError and TimeoutError are OSErrors)
        reason = getattr(e, 'reason', e)
        raise AgentError(f'No connection to {host(url)}: {reason}') from None
    if len(raw) > MAX_REPLY_BYTES:
        raise AgentError('The answer was too large to read.')
    try:
        reply = json.loads(raw)
    except ValueError:
        raise AgentError('The endpoint did not answer in JSON: is the address its API base (as a rule ending in /v1)?') from None
    if not isinstance(reply, dict):
        raise AgentError('The endpoint answered with something other than a chat completion.')
    return reply


def openai_tools() -> list[dict[str, Any]]:
    return [{'type': 'function', 'function': {'name': name, 'description': DESCRIPTIONS[name],
        'parameters': {'type': 'object', 'properties': properties, 'required': required}}}
        for name, (_, properties, required) in TOOL_PARAMS.items()]


def message_text(content:Any) -> str:
    """The text of a chat completion message's content, which is a string or, from some servers, a list of parts."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return ''.join(str(part.get('text', '')) for part in content if isinstance(part, dict) and part.get('type') in {'text', 'output_text'})
    return ''


class ChatRelay(QObject): # pyright: ignore[reportGeneralTypeIssues]
    """Carries the worker's results to the GUI thread."""
    reply = pyqtSignal(str)
    status = pyqtSignal(str)
    failed = pyqtSignal(str)
    done = pyqtSignal()


class AgentChat:
    """The conversation and its requests (run on a worker thread)."""

    def __init__(self, tools:RoastTools, relay:Any, keys:Callable[[AgentConfig], tuple[str, str]] = load_key) -> None:
        self.tools = tools
        self.relay = relay # a ChatRelay, or anything with its four signals
        self.keys = keys
        self.config:AgentConfig|None = None # the agent the conversation is with
        self.messages:list[dict[str, Any]] = [] # mirrored history, sent in full each turn (in the provider's own shape)
        self.busy = False

    # ---- the tools, by name (an OpenAI-compatible endpoint names the tool and gives its arguments as JSON)

    def call_tool(self, name:str, arguments:Any) -> str:
        def out(value:Any) -> str:
            return json.dumps(value, ensure_ascii=False, default=str)
        spec = TOOL_PARAMS.get(name)
        if spec is None:
            return out({'error': f'no tool named {name!r}'})
        status, properties, required = spec
        try:
            args = json.loads(arguments) if isinstance(arguments, str) and arguments.strip() else (arguments or {})
            if not isinstance(args, dict):
                raise ValueError('the arguments must be a JSON object')
            a = {k: v for k, v in args.items() if k in properties and v is not None}
            missing = [k for k in required if k not in a]
            if missing:
                raise ValueError(f'missing: {", ".join(missing)}')
            self.relay.status.emit(status)
            t = self.tools
            if name == 'get_live_roast':
                return out(t.live())
            if name == 'get_roast_curve':
                return out(t.curve(float(a.get('step_s', 10.0))))
            if name == 'list_roasts':
                return out(t.list_roasts(str(a.get('bean', '')), float(a.get('min_weight_g', 0.0)), float(a.get('max_weight_g', 0.0)),
                    int(a.get('limit', 20))))
            if name == 'get_roast':
                return out(t.get_roast(str(a['name']), float(a.get('step_s', 10.0))))
            if name == 'compare_with_history':
                return out(t.compare_with_history())
            if name == 'list_tastings':
                return out(t.list_tastings(str(a.get('roast', '')), str(a.get('bean', '')), str(a.get('method', '')), int(a.get('limit', 30))))
            if name == 'add_tasting':
                descriptors = a.get('descriptors')
                return out(t.add_tasting(str(a['roast']), str(a['method']), int(a.get('score', 0)), str(a.get('development', '')),
                    str(a.get('grinder', '')), str(a.get('grind', '')), float(a.get('dose_g', 0.0)), float(a.get('yield_g', 0.0)),
                    float(a.get('time_s', 0.0)), [str(d) for d in descriptors] if isinstance(descriptors, list) else None,
                    str(a.get('notes', ''))))
            if name == 'add_roast_note':
                return t.add_roast_note(str(a['text']))
            if name == 'get_bean_plan':
                return out(t.bean_plan(str(a.get('bean', ''))))
            if name == 'add_lesson':
                return t.add_lesson(str(a['text']), str(a.get('bean', '')))
            if name == 'list_reviews':
                return out(t.list_reviews())
            return out(t.get_review(str(a['name'])))
        except Exception as e: # pylint: disable=broad-except
            return out({'error': f'{type(e).__name__}: {e}'}) # told to the model, which may try again

    def tool_functions(self) -> list[Any]:
        from anthropic import beta_tool # pylint: disable=import-error
        t, d, relay = self.tools, DESCRIPTIONS, self.relay

        def out(value:Any) -> str:
            return json.dumps(value, ensure_ascii=False, default=str)

        @beta_tool(description=d['get_live_roast'])
        def get_live_roast() -> str:
            relay.status.emit('reading the live roast…')
            return out(t.live())

        @beta_tool(description=d['get_roast_curve'])
        def get_roast_curve(step_s:float = 10.0) -> str:
            """
            Args:
                step_s: Seconds between rows, at least 2.
            """
            relay.status.emit('reading the roast curve…')
            return out(t.curve(step_s))

        @beta_tool(description=d['list_roasts'])
        def list_roasts(bean:str = '', min_weight_g:float = 0.0, max_weight_g:float = 0.0, limit:int = 20) -> str:
            """
            Args:
                bean: Part of the bean name, case-insensitive; empty for all.
                min_weight_g: Smallest green weight in grams; 0 for no limit.
                max_weight_g: Largest green weight in grams; 0 for no limit.
                limit: How many roasts at most.
            """
            relay.status.emit('looking up past roasts…')
            return out(t.list_roasts(bean, min_weight_g, max_weight_g, limit))

        @beta_tool(description=d['get_roast'])
        def get_roast(name:str, step_s:float = 10.0) -> str:
            """
            Args:
                name: The roast's name or batch number.
                step_s: Seconds between curve rows, at least 2.
            """
            relay.status.emit(f'reading roast {name}…')
            return out(t.get_roast(name, step_s))

        @beta_tool(description=d['compare_with_history'])
        def compare_with_history() -> str:
            relay.status.emit('comparing with matched roasts…')
            return out(t.compare_with_history())

        @beta_tool(description=d['list_tastings'])
        def list_tastings(roast:str = '', bean:str = '', method:str = '', limit:int = 30) -> str:
            """
            Args:
                roast: A roast name or batch number; empty for all.
                bean: Part of the bean name; empty for all.
                method: A brew method; empty for all.
                limit: How many tastings at most.
            """
            relay.status.emit('reading the tasting log…')
            return out(t.list_tastings(roast, bean, method, limit))

        @beta_tool(description=d['add_tasting'])
        def add_tasting(roast:str, method:str, score:int = 0, development:str = '', grinder:str = '', grind:str = '',
                dose_g:float = 0.0, yield_g:float = 0.0, time_s:float = 0.0, descriptors:list[str]|None = None, notes:str = '') -> str:
            """
            Args:
                roast: The roast's name or batch number.
                method: The brew method.
                score: 1 to 5; 0 if not given.
                development: under, right or over; empty if not given.
                grinder: The grinder.
                grind: The grind setting as shown on the grinder.
                dose_g: Coffee dose in grams.
                yield_g: Beverage yield in grams.
                time_s: Brew or shot time in seconds.
                descriptors: Taste descriptors.
                notes: Anything else the operator said.
            """
            relay.status.emit('saving the tasting…')
            return out(t.add_tasting(roast, method, score, development, grinder, grind, dose_g, yield_g, time_s, descriptors, notes))

        @beta_tool(description=d['add_roast_note'])
        def add_roast_note(text:str) -> str:
            """
            Args:
                text: The note.
            """
            return t.add_roast_note(text)

        @beta_tool(description=d['get_bean_plan'])
        def get_bean_plan(bean:str = '') -> str:
            """
            Args:
                bean: The bean; empty for the bean on the roaster.
            """
            relay.status.emit('reading the plan for the bean…')
            return out(t.bean_plan(bean))

        @beta_tool(description=d['add_lesson'])
        def add_lesson(text:str, bean:str = '') -> str:
            """
            Args:
                text: What happened and what to do differently next time.
                bean: The bean; empty for the bean on the roaster.
            """
            relay.status.emit('keeping the lesson with the plan…')
            return t.add_lesson(text, bean)

        @beta_tool(description=d['list_reviews'])
        def list_reviews() -> str:
            relay.status.emit('looking up the reviews…')
            return out(t.list_reviews())

        @beta_tool(description=d['get_review'])
        def get_review(name:str) -> str:
            """
            Args:
                name: The review's name or the roast's batch number.
            """
            relay.status.emit('reading a review…')
            return out(t.get_review(name))

        return [get_live_roast, get_roast_curve, list_roasts, get_roast, compare_with_history, list_tastings, add_tasting, add_roast_note,
            get_bean_plan, add_lesson, list_reviews, get_review]

    @staticmethod
    def echo_content(content:list[Any]) -> list[Any]:
        """The assistant content to send back next turn. After a mid-output fallback, the thinking and tool_use blocks
        before the last fallback block are left out."""
        types = [getattr(b, 'type', '') for b in content]
        if 'fallback' not in types:
            return list(content)
        boundary = len(types) - 1 - types[::-1].index('fallback')
        return [b for i, b in enumerate(content) if i >= boundary or types[i] not in {'thinking', 'redacted_thinking', 'tool_use'}]

    def send(self, config:AgentConfig, text:str, effort:str) -> None:
        self.busy = True
        threading.Thread(target=self.run, args=(config, text, effort), daemon=True, name='agent-panel').start()

    def run(self, config:AgentConfig, text:str, effort:str) -> None:
        if config != self.config: # another agent: the conversation so far is in the shape of the one before
            self.messages.clear()
            self.config = config
        try:
            if config.provider == 'anthropic':
                self.run_anthropic(config, text, effort)
            else:
                self.run_openai(config, text)
        finally:
            self.busy = False
            self.relay.done.emit()

    def run_openai(self, config:AgentConfig, text:str) -> None:
        start = len(self.messages)
        self.messages.append({'role': 'user', 'content': text})
        try:
            for _ in range(MAX_ROUNDS):
                self.relay.status.emit('thinking…')
                reply = post_json(config.url.rstrip('/') + '/chat/completions', self.keys(config)[0],
                    {'model': config.model, 'messages': [{'role': 'system', 'content': SYSTEM}, *self.messages], 'tools': openai_tools()})
                choices = reply.get('choices')
                choice = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
                message = choice.get('message')
                if not isinstance(message, dict):
                    raise AgentError('The endpoint answered with something other than a chat completion.')
                calls = [c for c in (message.get('tool_calls') or []) if isinstance(c, dict) and isinstance(c.get('function'), dict)]
                said = message_text(message.get('content'))
                kept:dict[str, Any] = {'role': 'assistant', 'content': said}
                if calls:
                    kept['tool_calls'] = calls
                self.messages.append(kept)
                if said.strip():
                    self.relay.reply.emit(said.strip())
                if not calls:
                    if choice.get('finish_reason') == 'length':
                        self.relay.failed.emit('The answer was cut off (too long).')
                    return
                for call in calls:
                    function = call['function']
                    self.messages.append({'role': 'tool', 'tool_call_id': str(call.get('id', '')),
                        'content': self.call_tool(str(function.get('name', '')), function.get('arguments'))})
            self.relay.failed.emit('The agent kept calling tools without answering: stopped.')
        except AgentError as e:
            del self.messages[start:]
            self.relay.failed.emit(str(e))
        except Exception as e: # pylint: disable=broad-except
            del self.messages[start:]
            _log.exception(e)
            self.relay.failed.emit(f'Error: {e}')

    def run_anthropic(self, config:AgentConfig, text:str, effort:str) -> None:
        start = len(self.messages)
        try:
            import anthropic # pylint: disable=import-error
        except ImportError:
            self.relay.failed.emit("The 'anthropic' package is not installed (run dev\\setup-dev.ps1).")
            return
        self.messages.append({'role': 'user', 'content': text})
        try:
            client = anthropic.Anthropic(api_key=self.keys(config)[0], base_url=config.url)
            runner = client.beta.messages.tool_runner(
                model=config.model,
                max_tokens=MAX_TOKENS,
                system=SYSTEM,
                tools=self.tool_functions(),
                messages=cast(Any, list(self.messages)), # plain dicts and SDK blocks, as the API takes them
                thinking={'type': 'adaptive'},
                output_config={'effort': cast(Any, effort)}, # low | medium | high | xhigh | max
                cache_control={'type': 'ephemeral'},
                betas=[FALLBACK_BETA],
                fallbacks='default',
                thread=False, # send the whole (mirrored) history each turn
                max_iterations=MAX_ROUNDS,
            )
            self.relay.status.emit('thinking…')
            for message in runner:
                if message.stop_reason == 'refusal':
                    del self.messages[start:] # the refused turn is not kept
                    self.relay.failed.emit('The agent declined to answer that.')
                    break
                self.messages.append({'role': 'assistant', 'content': self.echo_content(message.content)})
                reply = '\n\n'.join(b.text for b in message.content if b.type == 'text' and b.text.strip())
                if reply:
                    self.relay.reply.emit(reply)
                if message.stop_reason == 'max_tokens':
                    if any(getattr(b, 'type', '') == 'tool_use' for b in message.content):
                        self.messages.pop() # an unfinished tool call cannot be sent back
                    self.relay.failed.emit('The answer was cut off (too long).')
                    break
                tool_response = runner.generate_tool_call_response()
                if tool_response is not None:
                    self.messages.append(dict(tool_response))
                    self.relay.status.emit('thinking…')
        except anthropic.AuthenticationError:
            del self.messages[start:]
            self.relay.failed.emit('The API key was not accepted. Tap “Agent settings” to change it.')
        except anthropic.PermissionDeniedError:
            del self.messages[start:]
            self.relay.failed.emit('This API key may not use this model.')
        except anthropic.NotFoundError:
            del self.messages[start:]
            self.relay.failed.emit(f'The Claude API has no model named {config.model}: check “Agent settings”.')
        except anthropic.RateLimitError:
            del self.messages[start:]
            self.relay.failed.emit('Rate limited by the Claude API: try again in a minute.')
        except anthropic.APIConnectionError:
            del self.messages[start:]
            self.relay.failed.emit('No connection to the Claude API: check the internet connection.')
        except anthropic.APIStatusError as e:
            del self.messages[start:]
            _log.error('Claude API error %s: %s', e.status_code, e.message)
            self.relay.failed.emit(f'Claude API error {e.status_code}: {e.message}')
        except Exception as e: # pylint: disable=broad-except
            del self.messages[start:]
            _log.exception(e)
            self.relay.failed.emit(f'Error: {e}')


class AgentSettingsDialog(QDialog):
    """Which agent the panel talks to: the kind of connection, its address, its model and its API key."""

    def __init__(self, parent:QWidget, mm:float) -> None:
        super().__init__(parent)
        from artisanlib.roast_assist import touch_style
        from artisanlib.touch_theme import dialog_room
        self.setWindowTitle('Agent settings')
        self.setStyleSheet(touch_style(mm))
        config = load_config()
        self.provider = config.provider
        # address and model per kind of connection, as typed in this dialog: one kind's model means nothing to the other
        self.typed:dict[str, tuple[str, str]] = {name: (spec['url'], spec['model']) for name, spec in PROVIDERS.items()}
        self.typed[config.provider] = (config.url, config.model)
        self.providers = QButtonGroup(self)
        provider_row = QHBoxLayout()
        self.provider_buttons:dict[str, QPushButton] = {}
        for name, spec in PROVIDERS.items():
            b = QPushButton(spec['label'])
            b.setObjectName(f'agent_provider_{name}')
            b.setCheckable(True)
            b.setChecked(name == config.provider)
            b.clicked.connect(lambda _=False, n=name: self.choose(n))
            self.providers.addButton(b)
            provider_row.addWidget(b)
            self.provider_buttons[name] = b
        self.info = QLabel()
        self.info.setWordWrap(True)
        self.url = QLineEdit(config.url)
        self.url.setObjectName('agent_url')
        self.model = QLineEdit(config.model)
        self.model.setObjectName('agent_model')
        self.model.setPlaceholderText('the model’s name, as the endpoint lists it')
        self.key = QLineEdit()
        self.key.setObjectName('agent_key')
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.stored = QLabel('The key is stored in the Windows Credential Manager on this computer, under the address it is '
            'for, and is only ever sent to that address. Leave the field empty to keep the key already stored.')
        self.stored.setWordWrap(True)
        self.message = QLabel()
        self.message.setObjectName('agent_settings_message')
        self.message.setWordWrap(True)
        save = QPushButton('Save')
        save.setObjectName('agent_settings_save')
        save.setDefault(True)
        save.clicked.connect(self.save)
        remove = QPushButton('Remove key')
        remove.setObjectName('agent_key_remove')
        remove.clicked.connect(self.remove)
        cancel = QPushButton('Cancel')
        cancel.clicked.connect(self.reject)
        buttons = QHBoxLayout()
        buttons.addWidget(remove)
        buttons.addStretch(1)
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        layout = QVBoxLayout(self)
        dialog_room(layout, mm)
        layout.addLayout(provider_row)
        layout.addWidget(self.info)
        for label, field in (('Address', self.url), ('Model', self.model), ('API key', self.key)):
            layout.addWidget(QLabel(label))
            layout.addWidget(field)
        layout.addWidget(self.stored)
        layout.addWidget(self.message)
        layout.addLayout(buttons)
        self.resize(int(150 * mm), int(120 * mm))
        self.show_provider()

    # another kind of connection: its own address and model (what was typed for the one before is kept for coming back)
    def choose(self, provider:str) -> None:
        self.typed[self.provider] = (self.url.text().strip(), self.model.text().strip())
        self.provider = provider
        url, model = self.typed[provider]
        self.url.setText(API_URL if provider == 'anthropic' else url)
        self.model.setText(model)
        self.key.clear() # a key typed for the other address is not this one's
        self.show_provider()

    def show_provider(self) -> None:
        spec = PROVIDERS[self.provider]
        self.info.setText(spec['help'])
        self.url.setReadOnly(self.provider == 'anthropic') # Claude's address is not a setting: the key goes nowhere else
        self.url.setEnabled(self.provider != 'anthropic')
        self.key.setPlaceholderText(spec['key'])
        self.message.setText('')

    def address(self) -> str:
        return API_URL if self.provider == 'anthropic' else self.url.text().strip().rstrip('/')

    def save(self) -> None:
        url, model, key = self.address(), self.model.text().strip(), self.key.text().strip()
        problem = url_problem(url) or ('' if model else 'Give the model’s name.')
        if problem:
            self.message.setText(problem)
            return
        if key:
            try:
                import keyring
                keyring.set_password(KEYRING_SERVICE, origin(url), key)
            except Exception as e: # pylint: disable=broad-except
                self.message.setText(f'Could not store the key: {e}')
                return
        settings = QSettings()
        settings.setValue('Assistant/agentProvider', self.provider)
        settings.setValue('Assistant/agentUrl', '' if self.provider == 'anthropic' else url)
        settings.setValue('Assistant/agentModel', model)
        self.accept()

    # removes the key stored for the address shown (and, for Claude's, the one kept under its earlier name)
    def remove(self) -> None:
        url = self.address()
        if url_problem(url):
            self.message.setText(url_problem(url))
            return
        entries = [(KEYRING_SERVICE, origin(url))] + ([LEGACY_KEYRING] if origin(url) == origin(API_URL) else [])
        for service, user in entries:
            try:
                import keyring
                keyring.delete_password(service, user)
            except Exception as e: # pylint: disable=broad-except
                _log.debug(e)
        self.message.setText(f'No key is stored for {host(url)} now.')


class ReplyView(QTextBrowser):
    """Shows the conversation as formatted text and nothing more. A reply is written from what the tools return, and
    that includes notes and names read from roast files, so it may carry a link or an image that nobody at the roaster
    wrote: no link is followed (a tap on one does nothing) and nothing is loaded from a file or the network."""

    def __init__(self) -> None:
        super().__init__()
        self.setOpenLinks(False)
        self.setOpenExternalLinks(False)

    @override
    def loadResource(self, type:int, name:QUrl) -> Any: # pylint: disable=redefined-builtin,unused-argument # noqa: A002 # Qt's parameter names
        return None


class AgentPanel(QDialog):
    """A non-modal chat window that stays above the main window."""

    def __init__(self, aw:'ApplicationWindow', assist:'RoastAssist|None', mm:float) -> None:
        super().__init__(aw, Qt.WindowType.Tool)
        from artisanlib.roast_assist import touch_style
        from artisanlib.touch_theme import dialog_room
        self.aw = aw
        self.mm = mm
        self.setObjectName('agent_panel')
        self.setWindowTitle('Agent')
        self.setModal(False)
        self.setStyleSheet(touch_style(mm))
        self.relay = ChatRelay()
        self.chat = AgentChat(RoastTools(aw, assist), self.relay)
        # load the SDK now, while the question is typed or picked: the first import takes seconds
        if load_config().provider == 'anthropic':
            threading.Thread(target=preload_sdk, daemon=True, name='agent-preload').start()
        self.transcript:list[tuple[str, str]] = []

        self.status = QLabel()
        self.status.setObjectName('agent_status')
        self.status.setWordWrap(True)
        settings_button = QPushButton('Agent settings')
        settings_button.setObjectName('agent_settings_button')
        settings_button.clicked.connect(self.edit_settings)
        new_button = QPushButton('New chat')
        new_button.setObjectName('agent_new')
        new_button.clicked.connect(self.new_chat)
        top = QHBoxLayout()
        top.addWidget(self.status, 1)
        top.addWidget(new_button)
        top.addWidget(settings_button)

        self.view = ReplyView()
        self.view.setObjectName('agent_view')
        self.view.setStyleSheet(f'font-size: {int(9 * mm * 0.36)}px;')

        quick = QGridLayout()
        self.quick_buttons:list[QPushButton] = []
        for i, (label, prompt, effort) in enumerate(QUICK_PROMPTS):
            b = QPushButton(label)
            b.setObjectName(f'agent_quick_{i}')
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.clicked.connect(lambda _=False, p=prompt, e=effort, l=label: self.ask(p, e, l))
            quick.addWidget(b, i // 2, i % 2)
            self.quick_buttons.append(b)
        self.input = QLineEdit()
        self.input.setObjectName('agent_input')
        self.input.setPlaceholderText('Ask about this roast…')
        self.input.returnPressed.connect(self.send_typed)
        self.send_button = QPushButton('Send')
        self.send_button.setObjectName('agent_send')
        self.send_button.clicked.connect(self.send_typed)
        row = QHBoxLayout()
        row.addWidget(self.input, 1)
        row.addWidget(self.send_button)

        layout = QVBoxLayout(self)
        dialog_room(layout, mm)
        layout.addLayout(top)
        layout.addWidget(self.view, 1)
        layout.addLayout(quick)
        layout.addLayout(row)

        self.relay.reply.connect(lambda text: self.add('Agent', text))
        self.relay.status.connect(self.set_working)
        self.relay.failed.connect(lambda text: self.add('Note', text))
        self.relay.done.connect(self.on_done)

        geometry = QSettings().value('Assistant/panelGeometry')
        if geometry is not None:
            self.restoreGeometry(geometry)
        else:
            self.resize(int(120 * mm), int(150 * mm))
        self.update_status()
        self.show_transcript()

    @override
    def closeEvent(self, a0:QCloseEvent|None) -> None: # pylint: disable=invalid-name
        QSettings().setValue('Assistant/panelGeometry', self.saveGeometry())
        super().closeEvent(a0)

    # which agent this is, and where its key comes from: the model's name and the address it is asked at
    def update_status(self) -> None:
        if self.chat.busy:
            return
        config = load_config()
        problem = config_problem(config)
        if problem:
            self.status.setText(problem)
            return
        source = key_source(config)
        self.status.setText(f'{config.model} · {host(config.url)} · ' + (f'key from {source}' if source else 'no key (this computer)'))

    def set_working(self, text:str) -> None:
        self.status.setText(f'The agent is {text}')

    def edit_settings(self) -> None:
        dlg = AgentSettingsDialog(self, self.mm)
        dlg.setObjectName('agent_settings_dialog')
        dlg.finished.connect(lambda _: self.update_status())
        dlg.open()

    def new_chat(self) -> None:
        if self.chat.busy:
            return
        self.chat.messages.clear()
        self.transcript.clear()
        self.show_transcript()

    def send_typed(self) -> None:
        text = self.input.text().strip()
        if text:
            self.input.clear()
            self.ask(text, str(QSettings().value('Assistant/effort', 'medium', type=str)), text)

    def ask(self, prompt:str, effort:str, shown:str) -> None:
        if self.chat.busy:
            return
        config = load_config()
        problem = config_problem(config)
        if problem:
            self.add('Note', problem)
            self.edit_settings()
            return
        if self.chat.config is not None and config != self.chat.config and self.transcript:
            self.add('Note', f'Now asking {config.model} at {host(config.url)}: it starts a new conversation.')
        self.add('You', shown)
        for b in (*self.quick_buttons, self.send_button):
            b.setEnabled(False)
        self.set_working('thinking…')
        self.chat.send(config, prompt, effort)

    def on_done(self) -> None:
        for b in (*self.quick_buttons, self.send_button):
            b.setEnabled(True)
        self.update_status()

    def add(self, who:str, text:str) -> None:
        self.transcript.append((who, text))
        self.show_transcript()

    def show_transcript(self) -> None:
        if not self.transcript:
            self.view.setMarkdown('Ask about the roast in progress, a past roast, or a tasting. The agent reads the roast '
                'data but cannot change the roaster.')
            return
        parts = []
        for who, text in self.transcript:
            parts.append(f'**{who}:** {text}' if who != 'Agent' else text)
        self.view.setMarkdown('\n\n---\n\n'.join(parts))
        bar = self.view.verticalScrollBar()
        if bar is not None:
            bar.setValue(bar.maximum())


_panel:AgentPanel|None = None


def install(aw:'ApplicationWindow', assist:'RoastAssist|None') -> None:
    if aw.app.artisanviewerMode:
        return
    from artisanlib.touch_controls import px_per_mm, add_menu_action
    mm = px_per_mm(aw)

    def show() -> None:
        global _panel # pylint: disable=global-statement
        if _panel is None:
            _panel = AgentPanel(aw, assist, mm)
        _panel.show()
        _panel.raise_()
        _panel.activateWindow()

    action = QAction(QApplication.translate('Menu', 'Agent panel'), aw)
    action.triggered.connect(show)
    add_menu_action(aw, action)
    if assist is not None:
        b = QPushButton('Ask\nagent')
        b.setObjectName('assist_agent')
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        b.clicked.connect(show)
        assist.actions.addWidget(b, 1, 3)
