#include "anlangc/status.h"

const char *anl_status_name(anl_status status) {
  switch (status) {
    case ANL_OK:
      return "OK";
    case ANL_ERR_INVALID_ARGUMENT:
      return "INVALID_ARGUMENT";
    case ANL_ERR_OOM:
      return "OUT_OF_MEMORY";
    case ANL_ERR_IO:
      return "IO";
    case ANL_ERR_FORMAT:
      return "FORMAT";
    case ANL_ERR_CHECK:
      return "CHECK";
    case ANL_ERR_NOT_IMPLEMENTED:
      return "NOT_IMPLEMENTED";
    case ANL_ERR_INTERNAL:
      return "INTERNAL";
  }
  return "UNKNOWN";
}
