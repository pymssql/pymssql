# -*- coding: utf-8 -*-
"""
Test user message hanler.
"""

import unittest

import pytest

from .helpers import config, mssqlconn

msgs = []


def user_msg_handler1(msgstate, severity, srvname, procname, line, msgtext):
    global msgs
    procname = procname.decode('ascii')
    msgtext = msgtext.decode('ascii')
    entry = ("msg_handler1: msgstate = %d, severity = %d, procname = '%s', "
             "line = %d, msgtext = '%s'") % (msgstate, severity, procname, line, msgtext)
    msgs.append(entry)


def user_msg_handler2(msgstate, severity, srvname, procname, line, msgtext):
    global msgs
    procname = procname.decode('ascii')
    msgtext = msgtext.decode('ascii')
    entry = ("msg_handler2: msgstate = %d, severity = %d, procname = '%s', "
             "line = %d, msgtext = '%s'") % (msgstate, severity, procname, line, msgtext)
    msgs.append(entry)


def wrong_signature_msg_handler():
    pass


@pytest.mark.mssql_server_required
class TestUserMsgHandler(unittest.TestCase):

    def test_basic_functionality(self):
        cnx = mssqlconn()
        try:
            cnx.set_msghandler(user_msg_handler1)
            msgs_before = len(msgs)
            cnx.execute_non_query("USE master")
            msgs_after = len(msgs)
            delta = msgs_after - msgs_before
            self.assertEqual(delta, 1)
            expect = ("msg_handler1: msgstate = 1, severity = 0, procname = ''"
                      ", line = 1, msgtext = 'Changed database context to 'master'.'")
            self.assertEqual(expect, msgs[msgs_after - 1])
        finally:
            cnx.close()

    def test_set_handler_to_none(self):
        cnx = mssqlconn()
        try:
            cnx.set_msghandler(None)
            msgs_before = len(msgs)
            cnx.execute_non_query("USE master")
            msgs_after = len(msgs)
            delta = msgs_after - msgs_before
            self.assertEqual(delta, 0)
        finally:
            cnx.close()

    def test_change_handler(self):
        cnx = mssqlconn()
        try:
            cnx.set_msghandler(user_msg_handler1)
            msgs_before = len(msgs)
            cnx.execute_non_query("USE master")
            msgs_after = len(msgs)
            delta = msgs_after - msgs_before
            self.assertEqual(delta, 1)
            expect = ("msg_handler1: msgstate = 1, severity = 0, procname = ''"
                      ", line = 1, msgtext = 'Changed database context to 'master'.'")
            self.assertEqual(expect, msgs[msgs_after - 1])

            cnx.set_msghandler(user_msg_handler2)
            msgs_before = len(msgs)
            cnx.execute_non_query("USE %s" % config.database)
            msgs_after = len(msgs)
            delta = msgs_after - msgs_before
            self.assertEqual(delta, 1)
            expect = ("msg_handler2: msgstate = 1, severity = 0, procname = ''"
                      ", line = 1, msgtext = 'Changed database context to '%s'.'") % config.database
            self.assertEqual(expect, msgs[msgs_after - 1])
        finally:
            cnx.close()

    def test_per_conn_handlers(self):
        cnx1 = mssqlconn()
        cnx2 = mssqlconn()
        try:
            cnx1.set_msghandler(user_msg_handler1)
            msgs_before = len(msgs)
            cnx1.execute_non_query("USE master")
            msgs_after = len(msgs)
            delta = msgs_after - msgs_before
            self.assertEqual(delta, 1)
            expect = ("msg_handler1: msgstate = 1, severity = 0, procname = ''"
                      ", line = 1, msgtext = 'Changed database context to 'master'.'")
            self.assertEqual(expect, msgs[msgs_after - 1])

            cnx2.set_msghandler(user_msg_handler2)
            msgs_before = len(msgs)
            cnx2.execute_non_query("USE %s" % config.database)
            msgs_after = len(msgs)
            delta = msgs_after - msgs_before
            self.assertEqual(delta, 1)
            expect = ("msg_handler2: msgstate = 1, severity = 0, procname = ''"
                      ", line = 1, msgtext = 'Changed database context to '%s'.'") % config.database
            self.assertEqual(expect, msgs[msgs_after - 1])
        finally:
            cnx1.close()
            cnx2.close()

    @staticmethod
    def user_msg_handler3(msgstate, severity, srvname, procname, line, msgtext):
        global msgs
        procname = procname.decode('ascii')
        msgtext = msgtext.decode('ascii')
        entry = ("msg_handler3 called")
        msgs.append(entry)

    def test_static_method_handler(self):
        cnx = mssqlconn()
        try:
            cnx.set_msghandler(self.user_msg_handler3)
            msgs_before = len(msgs)
            cnx.execute_non_query("USE master")
            msgs_after = len(msgs)
            delta = msgs_after - msgs_before
            self.assertEqual(delta, 1)
            expect = ("msg_handler3 called")
            self.assertEqual(expect, msgs[msgs_after - 1])
        finally:
            cnx.close()

    def test_wrong_signature_handler(self):
        cnx = mssqlconn()
        try:
            cnx.set_msghandler(wrong_signature_msg_handler)
            cnx.execute_non_query("USE master")
        finally:
            cnx.close()


# Characterization tests for routing DB-Library messages to their connection.
#
# The handlers find the connection a message belongs to; these tests pin that
# routing so it stays the same when the lookup changes from a scan of a global
# list to DB-Library user data. They describe existing behaviour, so they pass
# both before and after that change ("failing first" does not apply).


def _collecting_handler(sink):
    def handler(msgstate, severity, srvname, procname, line, msgtext):
        sink.append(msgtext.decode('utf-8'))
    return handler


@pytest.mark.mssql_server_required
def test_messages_route_to_their_own_connection_handler():
    """Each connection's PRINT output reaches only that connection's handler."""
    msgs1, msgs2 = [], []
    cnx1 = mssqlconn()
    cnx2 = mssqlconn()
    try:
        cnx1.set_msghandler(_collecting_handler(msgs1))
        cnx2.set_msghandler(_collecting_handler(msgs2))

        cnx1.execute_non_query("PRINT 'from-cnx1'")
        cnx2.execute_non_query("PRINT 'from-cnx2'")
        cnx1.execute_non_query("PRINT 'again-cnx1'")

        assert msgs1 == ['from-cnx1', 'again-cnx1']
        assert msgs2 == ['from-cnx2']
    finally:
        cnx1.close()
        cnx2.close()


@pytest.mark.mssql_server_required
def test_close_with_pending_messages_does_not_leak():
    """Closing a connection with unread results and messages affects no other."""
    msgs1, msgs2 = [], []
    cnx1 = mssqlconn()
    cnx2 = mssqlconn()
    try:
        cnx1.set_msghandler(_collecting_handler(msgs1))
        cnx2.set_msghandler(_collecting_handler(msgs2))

        # Leave the result set and the trailing message unread, then close.
        cnx1.execute_query(
            "PRINT 'before-close'; SELECT 1 AS a UNION ALL SELECT 2; "
            "RAISERROR('pending-cnx1', 10, 1)")
        cnx1.close()

        assert cnx2.execute_scalar("SELECT 42") == 42
        cnx2.execute_non_query("PRINT 'cnx2-ok'")
        assert msgs2 == ['cnx2-ok']
        assert all('cnx1' not in m and 'close' not in m for m in msgs2)
    finally:
        cnx1.close()
        cnx2.close()


@pytest.mark.mssql_server_required
def test_unclosed_connection_dropped_by_gc():
    """Dropping an open connection without close() leaves other connections working.

    While a global list holds every open connection, the dropped connection
    stays alive (and leaks). Once lookup uses DB-Library user data, the garbage
    collector deallocates it and __dealloc__ closes and detaches it.
    """
    import gc

    msgs1, msgs2 = [], []
    cnx1 = mssqlconn()
    cnx1.set_msghandler(_collecting_handler(msgs1))
    cnx1.execute_non_query("PRINT 'cnx1-dropped'")
    del cnx1
    gc.collect()

    cnx2 = mssqlconn()
    try:
        cnx2.set_msghandler(_collecting_handler(msgs2))
        cnx2.execute_non_query("PRINT 'cnx2-alive'")
        assert cnx2.execute_scalar("SELECT 7") == 7
        assert msgs2 == ['cnx2-alive']
    finally:
        cnx2.close()
    assert msgs1 == ['cnx1-dropped']
