"""Frame pacing shared by the serial demos."""


def uses_ack_pacing(fps, stream, pacing='auto'):
    # A streamed ACK follows a VBlank commit and already limits updates to
    # refresh. A second 60 Hz timer can drift past the next submission window.
    return pacing == 'auto' and stream and fps >= 60
