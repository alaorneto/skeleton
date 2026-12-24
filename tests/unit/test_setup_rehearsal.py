"""The helpers of the single-node rehearsal (#1520) that need no Django: the mail server and the text."""

import asyncio
import smtplib
import threading

from tools import setup_rehearsal


def test_the_mail_server_accepts_and_discards_a_message():
    ready, port, loop = threading.Event(), [], asyncio.new_event_loop()

    async def serve():
        server = await asyncio.start_server(setup_rehearsal._mail, "127.0.0.1", 0)
        port.append(server.sockets[0].getsockname()[1])
        ready.set()

    def run():
        asyncio.set_event_loop(loop)
        loop.run_until_complete(serve())
        loop.run_forever()

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    assert ready.wait(10)
    try:
        with smtplib.SMTP("127.0.0.1", port[0], timeout=10) as client:
            refused = client.sendmail("a@example.test", ["b@example.test"], "Subject: x\r\n\r\nbody\r\n")
        assert refused == {}
    finally:
        loop.call_soon_threadsafe(loop.stop)
        thread.join(10)


def test_the_reason_of_a_refusal_is_the_text_of_the_page():
    page = "<nav>menu</nav><main><style>x{}</style><p>Senha &amp; usu&aacute;rio <b>recusados</b></p></main>"
    assert setup_rehearsal.said(page) == "Senha & usuário recusados"


def test_the_answers_follow_the_order_of_the_setup():
    from skeleton.setup.steps import STEPS

    environment = {"REHEARSAL_PASSWORD": "p", "SKELETON_RUNTIME_DB_PASSWORD": "r", "REDIS_PASSWORD": "c"}
    steps = [name for name, _values in setup_rehearsal.answers(environment)]
    assert steps == [step.name for step in STEPS]
