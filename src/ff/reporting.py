import logging
from contextlib import suppress
from dataclasses import replace

from ff import FlattenError, FlattenRequest, FlattenResult, flatten_filelist


def flatten_with_logging(request: FlattenRequest, log: logging.Logger) -> FlattenResult:
    log.info(f"flattening input: {request.top_filelist}")
    try:
        result = flatten_filelist(replace(request, logger=log))
    except FlattenError as error:
        with suppress(SystemExit):
            log.fatal(str(error))
        raise
    log.info(f"flattened output: {result.output_filelist}")
    return result
