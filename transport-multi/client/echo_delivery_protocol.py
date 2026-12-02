"""Synthetic bounded delivery wrapper. Serialized, in-memory sessions only."""
import json
from echo_dependent_protocol import Controller, Worker, REQ, digest
from echo_multi_client import canon

MAX_ENVELOPE = 16384


def wire(msg):
    raw = canon(msg)
    if len(raw) > MAX_ENVELOPE:
        raise ValueError('envelope exceeds limit')
    return raw


def alive(endpoint):
    if endpoint.clock() >= endpoint.deadline:
        raise TimeoutError('session expired')


class DeliveryController(Controller):
    def __init__(self, *args, max_retries=3, **kwargs):
        super().__init__(*args, **kwargs)
        if not isinstance(max_retries, int) or max_retries < 0:
            raise ValueError('invalid retry limit')
        self.max_retries = max_retries
        self.retries = 0
        self.pending = self.previous = None
        self.closed = False
        self.closing = False

    def request(self):
        if self.closed or self.closing:
            raise ValueError('closing or closed')
        msg = super().request()
        self.pending = wire(msg)
        self.retries = 0
        return json.loads(self.pending)

    def retry(self):
        alive(self)
        if self.pending is None or self.closed:
            raise ValueError('no pending message')
        if self.retries >= self.max_retries:
            raise TimeoutError('retry budget exhausted')
        self.retries += 1
        return json.loads(self.pending)

    def accept(self, msg):
        alive(self)
        raw = wire(msg)
        if raw == self.previous:
            return False  # exact duplicate; never advance state
        if self.closed or self.pending is None:
            raise ValueError('no pending message')
        if self.closing:
            obj = self.unpack('runner', 'chat', 'close-receipt', msg)
            if obj != {'ack_sha256': digest(self.pending)}:
                raise ValueError('close receipt mismatch')
            self.closed = True
            self.closing = False
        else:
            super().accept(msg)
        self.previous = raw
        self.pending = None
        return True

    def close(self):
        alive(self)
        if self.phase != 'complete' or self.closed or self.closing or self.pending is not None:
            raise ValueError('cannot close')
        msg = self.pack('chat', 'runner', 'close-ack', {'response_sha256': digest(self.previous)})
        self.pending = wire(msg)
        self.closing = True
        self.retries = 0
        return json.loads(self.pending)


class DeliveryWorker(Worker):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.previous_request = self.previous_response = None
        self.closed = False
        self.executions = 0

    def respond(self, msg):
        alive(self)
        raw = wire(msg)
        if raw == self.previous_request:
            return json.loads(self.previous_response)  # same signed ciphertext, no reexecution
        if self.closed:
            raise ValueError('session closed')
        if self.phase == 'complete':
            obj = self.unpack('chat', 'runner', 'close-ack', msg)
            if obj != {'response_sha256': digest(self.previous_response)}:
                raise ValueError('close acknowledgement mismatch')
            out = self.pack('runner', 'chat', 'close-receipt', {'ack_sha256': digest(raw)})
            self.closed = True
        else:
            out = super().respond(msg)
            self.executions += 1
        self.previous_request = raw
        self.previous_response = wire(out)
        return json.loads(self.previous_response)
