#ifndef ANLANGC_TRAP_H
#define ANLANGC_TRAP_H

/*
 * Deterministic runtime traps for violated `proven` proof obligations,
 * checked slice bounds, and failed `check.cond` contract checks.
 *
 * The reference interpreter and LLVM native code print the same canonical
 * message line to stderr and exit with ANL_TRAP_EXIT_CODE. Non-proven
 * arithmetic modes (`wrap`, `checked`, `sat`) never use these traps.
 */
#define ANL_TRAP_EXIT_CODE 70
#define ANL_TRAP_PREFIX "anl trap: "

#define ANL_TRAP_BOUNDS_MESSAGE \
  ANL_TRAP_PREFIX "E_BOUNDS_PROOF_MISSING: bounds proof failed at runtime"
#define ANL_TRAP_ARITH_MESSAGE \
  ANL_TRAP_PREFIX "E_ARITH_PROOF_MISSING: arithmetic proof failed at runtime"
#define ANL_TRAP_DIV_ZERO_MESSAGE \
  ANL_TRAP_PREFIX "E_ARITH_PROOF_MISSING: division by zero was not proven away"
#define ANL_TRAP_DIV_OVERFLOW_MESSAGE \
  ANL_TRAP_PREFIX "E_ARITH_PROOF_MISSING: signed division overflow was not proven away"
#define ANL_TRAP_SHIFT_MESSAGE \
  ANL_TRAP_PREFIX "E_ARITH_PROOF_MISSING: shift proof failed at runtime"
#define ANL_TRAP_NEG_MESSAGE \
  ANL_TRAP_PREFIX "E_ARITH_PROOF_MISSING: negation proof failed at runtime"
#define ANL_TRAP_SLICE_BOUNDS_MESSAGE \
  ANL_TRAP_PREFIX "E_CONTROL_FLOW: slice bounds out of range"
#define ANL_TRAP_CONTRACT_MESSAGE \
  ANL_TRAP_PREFIX "E_CONTROL_FLOW: contract check failed"

#endif
