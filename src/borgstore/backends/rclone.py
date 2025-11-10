"""
Borgstore backend for rclone
"""

import os
import re
import requests
import subprocess
import json
import secrets
from typing import Iterator
import threading

from ._base import BackendBase, ItemInfo, validate_name
from .errors import (
    BackendError,
    BackendDoesNotExist,
    BackendMustNotBeOpen,
    BackendMustBeOpen,
    BackendAlreadyExists,
    ObjectNotFound,
)
from ..constants import TMP_SUFFIX

# rclone binary - expected to be on the path
RCLONE = "rclone"

# Debug HTTP requests and responses
if False:
    import logging
    import http.client as http_client

    http_client.HTTPConnection.debuglevel = 1
    logging.basicConfig()
    logging.getLogger().setLevel(logging.DEBUG)
    requests_log = logging.getLogger("requests.packages.urllib3")
    requests_log.setLevel(logging.DEBUG)
    requests_log.propagate = True


def get_rclone_backend(url):
    """get rclone URL
    rclone:remote:
    rclone:remote:path
    """
    # Check rclone is on the path
    try:
        info = json.loads(subprocess.check_output([RCLONE, "rc", "--loopback", "core/version"]))
    except Exception:
        raise BackendDoesNotExist("rclone binary not found on the path or not working properly")
    if info["decomposed"] < [1, 57, 0]:
        raise BackendDoesNotExist(f"rclone binary too old - need at least version v1.57.0 - found {info['version']}")
    rclone_regex = r"""
        rclone:
        (?P<path>(.*))
    """
    m = re.match(rclone_regex, url, re.VERBOSE)
    if m:
        return Rclone(path=m["path"])


class Rclone(BackendBase):
    """Borgstore backend for rclone

    This uses the rclone rc API to control an rclone rcd process.
    """
    precreate_dirs: bool = False
    HOST = 'localhost'
    TRIES = 3

    def __init__(self, path, *, do_fsync=False):
        self.path = path
        self.do_fsync = do_fsync
        self._session = None
        self._auth = secrets.token_urlsafe(32)
        self._lock = threading.Lock()
        self._closed = True

    def open(self):
        """
        Start using the rclone server
        """
        if not self._closed:
            raise BackendMustNotBeOpen("Rclone backend is already open")
        self._session = requests.Session()
        self._closed = False

    def close(self):
        """
        Stop using the rclone server
        """
        if self._closed:
            raise BackendMustBeOpen("Rclone backend is already closed")
        if self._session:
            self._session.close()
        self._closed = True

    def _requests(self, fn, *args, tries=1, **kwargs):
        """
        Runs a call to the requests function fn with *args and **kwargs

        It adds auth and decodes errors in a consistent way

        It returns the response object

        This will retry any 500 errors received from rclone tries times as these
        correspond to backend or protocol or Internet errors.

        Note that rclone will retry all operations internally except those which
        stream data.
        """
        if self._closed:
            raise BackendMustBeOpen("Rclone backend must be open")
        
        kwargs.setdefault('headers', {})
        kwargs['headers']['Authorization'] = f'Bearer {self._auth}'
        
        for attempt in range(tries):
            try:
                response = fn(*args, **kwargs)
                if response.status_code == 500 and attempt < tries - 1:
                    continue
                response.raise_for_status()
                return response
            except requests.exceptions.RequestException as e:
                if attempt == tries - 1:
                    raise BackendError(f"Rclone request failed: {str(e)}")

    def _rpc(self, command, json_input, **kwargs):
        """
        Run the rclone command over the rclone API

        Additional kwargs may be passed to requests
        """
        url = f'http://{self.HOST}:5572/{command}'
        response = self._requests(self._session.post, url, json=json_input, **kwargs)
        return response.json()

    def create(self):
        """create (initialize) the rclone storage"""
        if not self._closed:
            raise BackendMustNotBeOpen("Rclone backend must be closed to create")
        try:
            self._rpc('operations/mkdir', {'fs': self.path})
        except Exception as e:
            raise BackendError(f"Failed to create rclone storage: {str(e)}")

    def destroy(self):
        """completely remove the rclone storage (and its contents)"""
        if not self._closed:
            raise BackendMustNotBeOpen("Rclone backend must be closed to destroy")
        try:
            self._rpc('operations/purge', {'fs': self.path})
        except Exception as e:
            raise BackendError(f"Failed to destroy rclone storage: {str(e)}")

    def __enter__(self):
        self.open()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()

    def mkdir(self, name: str) -> None:
        """create directory/namespace <name>"""
        validate_name(name)
        remote_path = f"{self.path}/{name}"
        self._rpc('operations/mkdir', {'fs': remote_path})

    def rmdir(self, name: str) -> None:
        """remove directory/namespace <name>"""
        validate_name(name)
        remote_path = f"{self.path}/{name}"
        self._rpc('operations/rmdir', {'fs': remote_path})

    def _to_item_info(self, remote, item):
        """Converts an rclone item at remote into a borgstore ItemInfo"""
        name = os.path.basename(item['Path'])
        if name.endswith(TMP_SUFFIX):
            return None
        return ItemInfo(
            name=name,
            size=item.get('Size', 0),
            mtime=item.get('ModTime', 0),
            is_dir=item.get('IsDir', False)
        )

    def info(self, name) -> ItemInfo:
        """return information about <name>"""
        validate_name(name)
        remote_path = f"{self.path}/{name}"
        result = self._rpc('operations/stat', {'fs': remote_path})
        return self._to_item_info(remote_path, result['item'])

    def load(self, name: str, *, size=None, offset=0) -> bytes:
        """load value from <name>"""
        validate_name(name)
        remote_path = f"{self.path}/{name}"
        result = self._rpc('operations/cat', {
            'fs': remote_path,
            'offset': offset,
            'count': size
        })
        return result['content'].encode('utf-8')

    def store(self, name: str, value: bytes) -> None:
        """store <value> into <name>"""
        validate_name(name)
        remote_path = f"{self.path}/{name}"
        tmp_path = f"{remote_path}{TMP_SUFFIX}"
        
        # Write to temp file first
        self._rpc('operations/upload', {
            'fs': tmp_path,
            'content': value.decode('utf-8')
        })
        
        # Atomic rename
        self._rpc('operations/movefile', {
            'srcFs': self.path,
            'srcRemote': os.path.basename(tmp_path),
            'dstFs': self.path,
            'dstRemote': os.path.basename(remote_path)
        })

    def delete(self, name: str) -> None:
        """delete <name>"""
        validate_name(name)
        remote_path = f"{self.path}/{name}"
        self._rpc('operations/deletefile', {'fs': remote_path})

    def move(self, curr_name: str, new_name: str) -> None:
        """rename curr_name to new_name (overwrite target)"""
        validate_name(curr_name)
        validate_name(new_name)
        src_path = f"{self.path}/{curr_name}"
        dst_path = f"{self.path}/{new_name}"
        self._rpc('operations/movefile', {
            'srcFs': self.path,
            'srcRemote': os.path.basename(src_path),
            'dstFs': self.path,
            'dstRemote': os.path.basename(dst_path)
        })

    def list(self, name: str) -> Iterator[ItemInfo]:
        """list the contents of <name>, non-recursively.

        Does not yield TMP_SUFFIX items - usually they are either not finished
        uploading or they are leftover crap from aborted uploads.

        The yielded ItemInfos are sorted alphabetically by name.
        """
        validate_name(name)
        remote_path = f"{self.path}/{name}"
        result = self._rpc('operations/list', {
            'fs': remote_path,
            'opt': {'recurse': False}
        })
        
        items = []
        for item in result['list']:
            item_info = self._to_item_info(remote_path, item)
            if item_info:
                items.append(item_info)
        
        yield from sorted(items, key=lambda x: x.name)
