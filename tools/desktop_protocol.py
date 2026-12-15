"""Local, one-request-at-a-time JSON lines for both desktop workers."""
import contextlib
import json
import sys


def serve(desktop):
    try:
        for line in sys.stdin:
            request = {}
            try:
                parsed = json.loads(line)
                if not isinstance(parsed, dict):
                    raise ValueError('请求格式错误')
                request = parsed
                if request['action'] == 'shutdown':
                    return
                with contextlib.redirect_stdout(sys.stderr):
                    result = desktop.dispatch(request['action'], **request.get('args', {}))
                reply = dict(result=result)
            except Exception as error:
                reply = dict(error=str(error) or type(error).__name__)
            print(json.dumps(dict(id=request.get('id'), **reply), ensure_ascii=False), flush=True)
    finally:
        desktop.close()
