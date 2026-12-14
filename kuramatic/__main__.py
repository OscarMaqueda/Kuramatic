"""`python -m kuramatic` starts the web server (used by the Docker image)."""
import os

import uvicorn


def main() -> None:
    from .config import DataDirError, get_settings
    try:
        get_settings()
    except DataDirError as e:
        raise SystemExit(f'Kuramatic cannot start. {e}')
    uvicorn.run('kuramatic.main:app', host=os.environ.get('HOST', '0.0.0.0'),
                port=int(os.environ.get('PORT', '8000')), proxy_headers=True,
                forwarded_allow_ips=os.environ.get('FORWARDED_ALLOW_IPS', '127.0.0.1'),
                server_header=False, log_level=os.environ.get('LOG_LEVEL', 'info'))


if __name__ == '__main__':
    main()
