#ifndef ANLANG_STATUS_H
#define ANLANG_STATUS_H

typedef enum anl_status {
  ANL_OK = 0,
  ANL_ERR_INVALID_ARGUMENT,
  ANL_ERR_OOM,
  ANL_ERR_IO,
  ANL_ERR_FORMAT,
  ANL_ERR_CHECK,
  ANL_ERR_NOT_IMPLEMENTED,
  ANL_ERR_INTERNAL
} anl_status;

const char *anl_status_name(anl_status status);

#endif
