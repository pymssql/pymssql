# -*- coding: utf-8 -*-

import gc
import pymssql
import pytest

from .helpers import DroppingServer, rss_kib


@pytest.mark.xfail(reason="Memory test is not stable")
def test_memory_leak_on_unsuccessful_connect():
    """
    This test checks python process memory usage and not just unsuccessful
    connect path. Many other factors (i.e. garbage collection) affect memory
    usage pattern. So this is an indirect test which is somewhat flaky and
    because of that is marked 'xfail'.
    """
    with DroppingServer() as dropper:
        port = str(dropper.port)
        m0 = rss_kib()
        for i in range(10):
            gc.collect()
            try:
                pymssql.connect(server="127.0.0.1", port=port, user='username',
                                password='password')
            except:
                pass
            gc.collect()
            m1 = rss_kib()
            drss = m1 - m0
            print(i, "rss KiB=", m1, "drss:", drss)
            if i > 5:
                assert drss <= 0
            m0 = m1


if __name__ == '__main__':

    test_memory_leak_on_unsuccessful_connect()
