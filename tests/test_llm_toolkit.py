import pytest
from dabcheck import llm as L
from dabcheck.llm import ToolkitLLM, BudgetExceeded, get_llm, TRUNCATED


class FakePost:
    def __init__(self): self.replies = []; self.calls = []
    def reply(self, r): self.replies.append(r)
    @property
    def last(self): return self.calls[-1]
    def __call__(self, url, headers, body, timeout):
        self.calls.append({'url': url, 'headers': headers, 'body': body, 'timeout': timeout})
        r = self.replies[0] if len(self.replies) == 1 else self.replies.pop(0)
        if isinstance(r, Exception): raise r
        return r


@pytest.fixture
def fake_post(monkeypatch):
    f = FakePost()
    monkeypatch.setattr(L, '_post', f)
    return f


def msg(text, inp=100, out=10, cached=40, **extra):
    d = {'output': [{'type': 'reasoning', 'summary': []},
                    {'type': 'message', 'content': [{'type': 'output_text', 'text': text}]}],
         'usage': {'input_tokens': inp, 'output_tokens': out, 'input_tokens_details': {'cached_tokens': cached}}}
    d.update(extra); return d


def mk(**kw):
    return ToolkitLLM(model='gpt-5.6-terra', api_key='k', cache=False, allowed_models={'gpt-5.6-terra'}, **kw)


def test_toolkit_parses_responses_output(fake_post):
    fake_post.reply(msg('{"a": 1}'))
    llm = mk()
    assert llm.json('q') == {'a': 1}
    assert llm.usage.input_tokens == 100 and llm.usage.output_tokens == 10 and llm.usage.cache_read_tokens == 40
    assert fake_post.last['url'].endswith('/responses') and fake_post.last['body']['model'] == 'gpt-5.6-terra'
    assert fake_post.last['headers']['Authorization'] == 'Bearer k'
    b = fake_post.last['body']
    assert b['input'] == [{'role': 'user', 'content': 'q'}] and b['reasoning'] == {'effort': 'low'}
    assert b['max_output_tokens'] == 4096


def test_toolkit_system_becomes_instructions(fake_post):
    fake_post.reply(msg('x'))
    mk().complete('q', 'sys')
    assert fake_post.last['body']['instructions'] == 'sys'


def test_toolkit_refuses_other_model():
    llm = mk()
    with pytest.raises(ValueError): llm.complete('q', model='claude-haiku-5-5')


def test_toolkit_rejects_disallowed_default_model():
    with pytest.raises(ValueError):
        ToolkitLLM(model='gpt-5.6-terra', api_key='k', cache=False, allowed_models={'other'})


def test_toolkit_budget_stops_new_calls(fake_post):
    fake_post.reply(msg('x', inp=1_000_000, out=0, cached=0))   # nominal $1.25
    llm = mk(budget_usd=1.0)
    llm.complete('a')
    assert llm.usage.cost_usd == pytest.approx(1.25)
    with pytest.raises(BudgetExceeded): llm.complete('b')
    assert len(fake_post.calls) == 1


def test_toolkit_truncated_marker_and_not_cached(fake_post, tmp_path):
    fake_post.reply(msg('part', status='incomplete', incomplete_details={'reason': 'max_output_tokens'}))
    llm = ToolkitLLM(model='gpt-5.6-terra', api_key='k', cache=True, cache_dir=tmp_path)
    assert llm.complete('q').endswith(TRUNCATED)
    llm.complete('q')
    assert len(fake_post.calls) == 2


def test_toolkit_disk_cache(fake_post, tmp_path):
    fake_post.reply(msg('hello'))
    llm = ToolkitLLM(model='gpt-5.6-terra', api_key='k', cache=True, cache_dir=tmp_path)
    assert llm.complete('q') == 'hello' and llm.complete('q') == 'hello'
    assert len(fake_post.calls) == 1 and llm.usage.cached_calls == 1


def test_toolkit_retries_on_429_then_succeeds(fake_post, monkeypatch):
    monkeypatch.setattr(L.time, 'sleep', lambda s: None)
    fake_post.reply(L.HTTPStatusError(429, 'slow down'))
    fake_post.reply(L.HTTPStatusError(503, 'down'))
    fake_post.reply(msg('ok'))
    assert mk().complete('q') == 'ok' and len(fake_post.calls) == 3


def test_toolkit_does_not_retry_401(fake_post, monkeypatch):
    monkeypatch.setattr(L.time, 'sleep', lambda s: None)
    fake_post.reply(L.HTTPStatusError(401, 'bad key'))
    with pytest.raises(L.HTTPStatusError): mk().complete('q')
    assert len(fake_post.calls) == 1


def test_toolkit_chat_sends_turns(fake_post):
    fake_post.reply(msg('x'))
    mk().chat([{'role': 'user', 'content': 'a'}, {'role': 'assistant', 'content': 'b'}, {'role': 'user', 'content': 'c'}])
    assert [m['role'] for m in fake_post.last['body']['input']] == ['user', 'assistant', 'user']


def test_get_llm_provider_env(monkeypatch, tmp_path):
    key = tmp_path / 'key'; key.write_text('secret\n')
    monkeypatch.setattr(L, '_default', None); monkeypatch.setattr(L, '_default_provider', None)
    monkeypatch.setenv('DABCHECK_PROVIDER', 'toolkit')
    monkeypatch.setattr(L, 'TOOLKIT_KEY_FILE', key)
    monkeypatch.setattr(L, 'DEFAULT_MODEL', 'gpt-5.6-terra'); monkeypatch.setattr(L, 'CHEAP_MODEL', 'gpt-5.6-terra')
    got = get_llm()
    assert isinstance(got, ToolkitLLM) and got.api_key == 'secret'


def test_get_llm_returns_injected_default(monkeypatch):
    sentinel = L.MockLLM()
    monkeypatch.delenv('DABCHECK_PROVIDER', raising=False)
    monkeypatch.setattr(L, '_default', sentinel); monkeypatch.setattr(L, '_default_provider', None)
    assert get_llm() is sentinel


def test_toolkit_empty_reply_is_truncated_and_not_cached(fake_post, tmp_path):
    fake_post.reply(msg('', out=4096))
    llm = ToolkitLLM(model='gpt-5.6-terra', api_key='k', cache=True, cache_dir=tmp_path)
    assert llm.complete('q').endswith(TRUNCATED)
    llm.complete('q')
    assert len(fake_post.calls) == 2


def test_post_uses_proxy_even_when_no_proxy_matches(monkeypatch):
    from dabcheck import llm as L
    monkeypatch.setenv('HTTPS_PROXY', 'http://proxy.example:3128'); monkeypatch.setenv('NO_PROXY', 'localhost,.umich.edu')
    assert L._proxy_map() == {'https': 'http://proxy.example:3128', 'http': 'http://proxy.example:3128'}
    monkeypatch.delenv('HTTPS_PROXY'); monkeypatch.delenv('https_proxy', raising=False)
    assert L._proxy_map() == {}
    L._opener()


def test_post_sets_proxy_on_request_despite_no_proxy(monkeypatch):
    from dabcheck import llm as L
    seen = {}

    class FakeOpener:
        def open(self, req, timeout=None):
            seen['host'] = req.host; seen['type'] = req.type; seen['full'] = req.full_url; seen['hosthdr'] = req.get_header('Host')
            raise OSError('stop')
    monkeypatch.setattr(L, '_opener', lambda: FakeOpener())
    monkeypatch.setenv('HTTPS_PROXY', 'http://proxy.example:3128'); monkeypatch.setenv('NO_PROXY', '.umich.edu')
    with pytest.raises(OSError): L._post('https://api.toolkit.umgpt.umich.edu/v1/x', {}, {}, 5)
    assert seen['host'] == 'proxy.example:3128' and seen['hosthdr'] == 'api.toolkit.umgpt.umich.edu'
    monkeypatch.delenv('HTTPS_PROXY'); monkeypatch.delenv('https_proxy', raising=False)
    with pytest.raises(OSError): L._post('https://api.toolkit.umgpt.umich.edu/v1/x', {}, {}, 5)
    assert seen['host'] == 'api.toolkit.umgpt.umich.edu'
