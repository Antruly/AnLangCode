#ifndef ANLANG_WIN32_RUNTIME_H
#define ANLANG_WIN32_RUNTIME_H

/* Shared Win32 helpers for the AnLang runtime.  Errors are normalized to the
   Linux/AnLang errno numbering used by std.errno on every platform, rather
   than the Windows CRT / Winsock numbering. */

#ifdef _WIN32
#ifndef _CRT_SECURE_NO_WARNINGS
#define _CRT_SECURE_NO_WARNINGS
#endif
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef _WIN32_WINNT
#define _WIN32_WINNT 0x0600
#endif

#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <io.h>
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define ANL_EPERM 1
#define ANL_ENOENT 2
#define ANL_EINTR 4
#define ANL_EIO 5
#define ANL_EBADF 9
#define ANL_EAGAIN 11
#define ANL_ENOMEM 12
#define ANL_EACCES 13
#define ANL_EFAULT 14
#define ANL_EBUSY 16
#define ANL_EEXIST 17
#define ANL_ENOTDIR 20
#define ANL_EISDIR 21
#define ANL_EINVAL 22
#define ANL_ENFILE 23
#define ANL_EMFILE 24
#define ANL_ENOSPC 28
#define ANL_ESPIPE 29
#define ANL_EPIPE 32
#define ANL_ENAMETOOLONG 36
#define ANL_ENOSYS 38
#define ANL_ENOTEMPTY 39
#define ANL_EMSGSIZE 90
#define ANL_EOPNOTSUPP 95
#define ANL_EAFNOSUPPORT 97
#define ANL_EADDRINUSE 98
#define ANL_EADDRNOTAVAIL 99
#define ANL_ENOTCONN 107
#define ANL_ETIMEDOUT 110
#define ANL_ECONNREFUSED 111
#define ANL_ECONNRESET 104
#define ANL_ECONNABORTED 103
#define ANL_ENOBUFS 105
#define ANL_EINPROGRESS 115
#define ANL_ECANCELED 125
#define ANL_ENOTSOCK 88

static inline int anl_win_map_wsa(int code) {
  switch (code) {
    case WSAEWOULDBLOCK: return ANL_EAGAIN;
    case WSAEINTR: return ANL_EINTR;
    case WSAECONNRESET: return ANL_ECONNRESET;
    case WSAECONNREFUSED: return ANL_ECONNREFUSED;
    case WSAETIMEDOUT: return ANL_ETIMEDOUT;
    case WSAEADDRINUSE: return ANL_EADDRINUSE;
    case WSAEADDRNOTAVAIL: return ANL_EADDRNOTAVAIL;
    case WSAENOTSOCK: return ANL_ENOTSOCK;
    case WSAEBADF: return ANL_EBADF;
    case WSAEINVAL: return ANL_EINVAL;
    case WSAENOBUFS: return ANL_ENOBUFS;
    case WSAEMSGSIZE: return ANL_EMSGSIZE;
    case WSAESHUTDOWN: return ANL_EPIPE;
    case WSAECONNABORTED: return ANL_ECONNABORTED;
    case WSAEAFNOSUPPORT: return ANL_EAFNOSUPPORT;
    case WSAEOPNOTSUPP: return ANL_EOPNOTSUPP;
    case WSAEINPROGRESS: return ANL_EINPROGRESS;
    case WSAEALREADY: return ANL_EINPROGRESS;
    case WSAENOTCONN: return ANL_ENOTCONN;
    case WSAEACCES: return ANL_EACCES;
    default: return ANL_EIO;
  }
}

static inline int anl_win_map_winerror(DWORD code) {
  switch (code) {
    case ERROR_SUCCESS: return 0;
    case ERROR_FILE_NOT_FOUND:
    case ERROR_PATH_NOT_FOUND:
    case ERROR_INVALID_DRIVE: return ANL_ENOENT;
    case ERROR_ACCESS_DENIED:
    case ERROR_WRITE_PROTECT: return ANL_EACCES;
    case ERROR_SHARING_VIOLATION: return ANL_EBUSY;
    case ERROR_FILE_EXISTS:
    case ERROR_ALREADY_EXISTS: return ANL_EEXIST;
    case ERROR_INVALID_HANDLE: return ANL_EBADF;
    case ERROR_NOT_ENOUGH_MEMORY:
    case ERROR_OUTOFMEMORY: return ANL_ENOMEM;
    case ERROR_INVALID_PARAMETER: return ANL_EINVAL;
    case ERROR_DIR_NOT_EMPTY: return ANL_ENOTEMPTY;
    case ERROR_FILENAME_EXCED_RANGE: return ANL_ENAMETOOLONG;
    case ERROR_OPERATION_ABORTED: return ANL_ECANCELED;
    case ERROR_BROKEN_PIPE:
    case ERROR_NO_DATA: return ANL_EPIPE;
    case ERROR_NOT_SUPPORTED: return ANL_EOPNOTSUPP;
    case ERROR_INVALID_FUNCTION: return ANL_ENOSYS;
    default: return ANL_EIO;
  }
}

static inline INIT_ONCE* anl_win_wsa_once_ptr(void) {
  static INIT_ONCE once = INIT_ONCE_STATIC_INIT;
  return &once;
}

static BOOL CALLBACK anl_win_wsa_init_cb(PINIT_ONCE once, PVOID param,
                                         PVOID *ctx) {
  (void)once;
  (void)param;
  (void)ctx;
  WSADATA data;
  return WSAStartup(MAKEWORD(2, 2), &data) == 0;
}

static inline int anl_win_wsa_startup(void) {
  if (InitOnceExecuteOnce(anl_win_wsa_once_ptr(), anl_win_wsa_init_cb,
                          NULL, NULL)) {
    return 0;
  }
  errno = ANL_EIO;
  return -1;
}

#endif /* _WIN32 */
#endif /* ANLANG_WIN32_RUNTIME_H */
