"""Official Sign in with ChatGPT plan transport. No key fallback, no tools, no retries."""
import http.client
import json
import re
import ssl
import time
from contextlib import contextmanager

class ChatError(ValueError): pass
def require(ok, msg):
    if not ok: raise ChatError(msg)

EFFORT = frozenset('none minimal low medium high xhigh max'.split())
# Public Responses API compatibility, distinct from actual account entitlement.
DOCUMENTED = {'gpt-6.2-astra': ['low','medium','high','xhigh','max'],
              'gpt-6.2-sol': ['low','medium','high','xhigh','max']}

def _json(raw):
    def pairs(xs):
        d = {}
        for k, v in xs:
            require(k not in d, 'duplicate JSON key')
            d[k] = v
        return d
    def bad(_): raise ChatError('invalid JSON constant')
    try: return json.loads(raw, object_pairs_hook=pairs, parse_constant=bad)
    except (ValueError, RecursionError, UnicodeError): raise ChatError('invalid upstream JSON') from None

@contextmanager
def _open(path, token, body=None):
    require(path in ('/v1/models', '/v1/responses'), 'unsupported route')
    c = http.client.HTTPSConnection('api.openai.com', timeout=20, context=ssl.create_default_context())
    try:
        head = {'Authorization': 'Bearer '+token,
                'Accept': 'application/json' if body is None else 'text/event-stream'}
        if body is not None: head['Content-Type'] = 'application/json'
        c.request('GET' if body is None else 'POST', path,
                  body=None if body is None else json.dumps(body).encode(), headers=head)
        rsp = c.getresponse()
        require(rsp.status == 200, 'OpenAI HTTP '+str(rsp.status)+'; request not retried')
        expected = 'application/json' if body is None else 'text/event-stream'
        require(rsp.headers.get_content_type() == expected, 'unexpected upstream content type')
        yield rsp
    except (OSError, http.client.HTTPException, UnicodeError):
        raise ChatError('transport unavailable or interrupted; request not retried') from None
    finally: c.close()

def _chunks(rsp, cap):
    end, size = time.monotonic()+120, 0
    while True:
        require(time.monotonic() < end, 'deadline; outcome unconfirmed; no retry')
        chunk = rsp.read1(8192)
        if not chunk: return
        size += len(chunk); require(size <= cap, 'upstream data limit')
        yield chunk

def _events(rsp):
    buf, lines, event_bytes = b'', [], 0
    for part in _chunks(rsp, 4*1024*1024):
        buf += part
        while b'\n' in buf:
            line, buf = buf.split(b'\n',1); line = line.rstrip(b'\r')
            require(len(line) <= 1024*1024, 'event line too large')
            if not line:
                if lines:
                    data = b'\n'.join(lines)
                    require(data != b'[DONE]', 'terminal marker before response completion; no automatic retry')
                    ev = _json(data); require(isinstance(ev,dict), 'invalid event'); yield ev
                lines, event_bytes = [], 0
            elif line.startswith(b'data:'):
                val = line[5:]
                if val.startswith(b' '): val=val[1:]
                event_bytes += len(val)+1; require(event_bytes <= 1024*1024, 'event too large')
                lines.append(val)
        require(len(buf) <= 1024*1024, 'event line too large')

class AccountChat:
    def __init__(self, token, scopes):
        require(isinstance(token,str) and re.fullmatch(r'[!-~]{1,16384}',token), 'invalid OAuth credential')
        require(isinstance(scopes,(list,tuple,set)) and all(isinstance(s,str) for s in scopes) and {'resource.invoke','chatgpt.tokens.use.direct'} <= set(scopes),'ChatGPT plan usage not authorized')
        self._token = token
    def models(self):
        with _open('/v1/models', self._token) as r:
            doc = _json(b''.join(_chunks(r,2*1024*1024)))
        rows = doc.get('models') if isinstance(doc,dict) else None
        require(isinstance(rows,list) and len(rows)<=4096, 'unrecognized account catalog')
        result = {}
        for row in rows:
            if not isinstance(row,dict) or row.get('visibility')!='list': continue
            slug = row.get('slug')
            require(isinstance(slug,str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}',slug) and slug not in result, 'invalid/duplicate model slug')
            levels = row.get('supported_reasoning_levels')
            explicit = []
            if isinstance(levels,list):
                for level in levels:
                    value = level.get('effort') if isinstance(level,dict) else None
                    if isinstance(value,str) and value in EFFORT and value not in explicit: explicit.append(value)
            source='catalog'
            if levels is None:
                explicit=list(DOCUMENTED.get(slug,[]));source='public Responses documentation' if explicit else 'not advertised'
            label=row.get('display_name')
            result[slug]={'label':label if isinstance(label,str) else slug, 'efforts':explicit,'effort_source':source}
        return result
    def chat(self, model, effort, history, *, approve_usage=False, require_hard_output_budget=False):
        require(approve_usage is True, 'explicit plan usage approval required')
        # Sign in with ChatGPT preview forbids max_output_tokens. Local caps do not bound plan usage.
        require(require_hard_output_budget is False, 'hard output budget unavailable for ChatGPT plan transport; no request sent')
        require(isinstance(history,list) and 1<=len(history)<=33 and len(history)%2==1,'expected alternating local chat history')
        clean=[]; size=0
        for i,row in enumerate(history):
            role='user' if i%2==0 else 'assistant'
            require(isinstance(row,dict) and set(row)=={'role','content'} and row['role']==role and isinstance(row['content'],str) and row['content'].strip(),'invalid chat input')
            size+=len(row['content'].encode());require(size<=65536,'chat context too large')
            clean.append({'role':role,'content':row['content']})
        cat=self.models();require(isinstance(model,str) and model in cat,'model not offered for selected account')
        require(effort is None or effort in cat[model]['efforts'], 'exact reasoning effort not available for this transport')
        body={'model':model,'input':clean,'store':False,'stream':True}
        if effort is not None: body['reasoning']={'effort':effort}
        chunks={}; closed_parts=set(); chars=0; response_id=None; sequence=-1
        with _open('/v1/responses',self._token,body) as r:
            for ev in _events(r):
                kind=ev.get('type'); seq=ev.get('sequence_number')
                if kind in ('error','response.failed','response.incomplete'):
                    raise ChatError('response not completed; no automatic retry')
                require(type(seq) is int and sequence < seq <= 2147483647, 'missing or unordered stream sequence')
                sequence=seq
                if kind=='response.created':
                    created=ev.get('response')
                    rid=created.get('id') if isinstance(created,dict) else None
                    require(response_id is None and isinstance(rid,str) and 0<len(rid)<=256,'invalid response identity')
                    response_id=rid
                    continue
                require(response_id is not None,'stream missing response creation')
                if 'response' in ev:
                    nested=ev['response']
                    require(isinstance(nested,dict) and nested.get('id')==response_id,'contradictory stream response identity')
                if kind in ('response.output_text.delta','response.refusal.delta','response.output_text.done','response.refusal.done'):
                    item=ev.get('item_id'); oi=ev.get('output_index'); ci=ev.get('content_index')
                    require(isinstance(item,str) and 0<len(item)<=256 and type(oi) is int and 0<=oi<1024 and type(ci) is int and 0<=ci<1024,'invalid stream item identity')
                    key=(oi,ci,item,kind.split('.')[1])
                    require(key not in closed_parts,'stream text already finalized')
                    if kind.endswith('.done'):
                        value=ev.get('refusal' if key[3]=='refusal' else 'text')
                        require(isinstance(value,str) and key in chunks and value==''.join(chunks[key]),'text completion does not match streamed item')
                        closed_parts.add(key)
                        continue
                    delta=ev.get('delta');require(isinstance(delta,str),'invalid text delta')
                    chars+=len(delta);require(chars<=262144,'response exceeds text limit')
                    require(key in chunks or len(chunks)<1024,'too many stream parts')
                    chunks.setdefault(key,[]).append(delta)
                if kind=='response.completed':
                    final=ev.get('response')
                    require(isinstance(final,dict) and final.get('status')=='completed' and final.get('id')==response_id,'completion identity/status mismatch')
                    rows=final.get('output'); require(isinstance(rows,list) and len(rows)<=1024,'invalid final output')
                    parts=[]; seen=set(); refusal=False; total=0
                    for oi,row in enumerate(rows):
                        require(isinstance(row,dict),'invalid final item')
                        if row.get('type')!='message': continue
                        item=row.get('id'); contents=row.get('content')
                        require(isinstance(item,str) and 0<len(item)<=256 and row.get('role')=='assistant' and row.get('status')=='completed' and isinstance(contents,list) and len(contents)<=1024,'invalid final message')
                        for ci,part in enumerate(contents):
                            require(isinstance(part,dict) and part.get('type') in ('output_text','refusal'),'invalid final text part')
                            kind=part['type']; value=part.get('refusal' if kind=='refusal' else 'text')
                            require(isinstance(value,str),'invalid final text')
                            key=(oi,ci,item,kind)
                            require(key in chunks and value==''.join(chunks[key]),'final text does not match streamed item')
                            seen.add(key); total+=len(value)
                            require(len(seen)<=1024 and total<=262144,'final output exceeds limit')
                            parts.append(value); refusal=refusal or kind=='refusal'
                    text=''.join(parts)
                    require(seen==set(chunks) and text.strip(),'missing or inconsistent final text')
                    rm=final.get('model');reason=final.get('reasoning');re=reason.get('effort') if isinstance(reason,dict) else None
                    return {'text':text,'outcome':'refused' if refusal else 'completed',
                            'requested_model':model,'requested_effort':effort,'reported_model':rm if isinstance(rm,str) else None,
                            'reported_effort':re if isinstance(re,str) else None,'model_match':None if not isinstance(rm,str) else model==rm,
                            'effort_match':None if effort is None or not isinstance(re,str) else effort==re,
                            'effort_attested':False,'sse_coherent':True}
        raise ChatError('stream ended without completed inference; no automatic retry')
