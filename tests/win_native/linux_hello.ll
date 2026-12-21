; anlang LLVM IR v1
target triple = "x86_64-pc-linux-gnu"

define dso_local i32 @main(i32 %anl_argc, ptr %anl_argv) nounwind {
entry:
  %anl_ac = sub i32 %anl_argc, 1
  %anl_ac64 = sext i32 %anl_ac to i64
  store i64 %anl_ac64, ptr @anl_argc
  %anl_av = getelementptr ptr, ptr %anl_argv, i64 1
  store ptr %anl_av, ptr @anl_argv
  br label %bb_entry
bb_entry:
  %v0 = load ptr, ptr @stdout
  %v1 = call i64 @fwrite(ptr @.anlstr0, i64 1, i64 13, ptr %v0)
  %v2 = load ptr, ptr @stdout
  %v3 = call i64 @fwrite(ptr @.anlstr1, i64 1, i64 1, ptr %v2)
  call void @anl_str_cleanup()
  ret i32 0
bb_anl_unreachable:
  unreachable
}

@anl_str_head = internal global ptr null
@anl_str_lock = internal global i32 0
@anl_argc = internal global i64 0
@anl_argv = internal global ptr null
@anl_region_tokens = internal global ptr null
define internal void @anl_str_lock_acquire() nounwind {
entry:
  br label %try
try:
  %old = atomicrmw xchg ptr @anl_str_lock, i32 1 seq_cst
  %busy = icmp ne i32 %old, 0
  br i1 %busy, label %wait, label %done
wait:
  %st = load atomic i32, ptr @anl_str_lock seq_cst, align 4
  %still = icmp ne i32 %st, 0
  br i1 %still, label %wait, label %try
done:
  ret void
}
define internal void @anl_str_lock_release() nounwind {
entry:
  store atomic i32 0, ptr @anl_str_lock seq_cst, align 4
  ret void
}
define internal ptr @anl_alloc_or_abort(i64 %size) nounwind {
entry:
  %z = icmp eq i64 %size, 0
  %sz0 = select i1 %z, i64 1, i64 %size
  %sz = add i64 %sz0, 16
  %ov = icmp ult i64 %sz, %sz0
  br i1 %ov, label %fail, label %alloc
alloc:
  %raw = call ptr @malloc(i64 %sz)
  %null = icmp eq ptr %raw, null
  br i1 %null, label %fail, label %ok
fail:
  call void @abort()
  unreachable
ok:
  call void @anl_str_lock_acquire()
  %old = load ptr, ptr @anl_str_head
  store ptr %old, ptr %raw
  store ptr %raw, ptr @anl_str_head
  call void @anl_str_lock_release()
  %p = getelementptr i8, ptr %raw, i64 16
  ret ptr %p
}
define internal dso_local void @anl_str_cleanup() nounwind {
entry:
  call void @anl_str_lock_acquire()
  %h = load ptr, ptr @anl_str_head
  store ptr null, ptr @anl_str_head
  %rt = load ptr, ptr @anl_region_tokens
  store ptr null, ptr @anl_region_tokens
  call void @anl_str_lock_release()
  br label %loop
loop:
  %p = phi ptr [ %h, %entry ], [ %next, %body ]
  %isnull = icmp eq ptr %p, null
  br i1 %isnull, label %rtloop_pre, label %body
body:
  %next = load ptr, ptr %p
  call void @free(ptr %p)
  br label %loop
rtloop_pre:
  br label %rtloop
rtloop:
  %tp = phi ptr [ %rt, %rtloop_pre ], [ %tnext, %rtbody ]
  %tisnull = icmp eq ptr %tp, null
  br i1 %tisnull, label %done, label %rtbody
rtbody:
  %tnext = load ptr, ptr %tp
  call void @anl_obj_free(ptr %tp)
  br label %rtloop
done:
  ret void
}
define internal dso_local ptr @anl_obj_alloc_align(i64 %size, i64 %align) nounwind {
entry:
  %small = icmp ult i64 %align, 8
  %a0 = select i1 %small, i64 8, i64 %align
  %z = icmp eq i64 %size, 0
  %s0 = select i1 %z, i64 1, i64 %size
  %t1 = add i64 %s0, %a0
  %ov1 = icmp ult i64 %t1, %s0
  %rawsz = add i64 %t1, 8
  %ov2 = icmp ult i64 %rawsz, %t1
  %am1 = sub i64 %a0, 1
  %pow = and i64 %a0, %am1
  %np = icmp ne i64 %pow, 0
  %b1 = or i1 %ov1, %ov2
  %bad = or i1 %b1, %np
  br i1 %bad, label %fail, label %alloc
alloc:
  %raw = call ptr @malloc(i64 %rawsz)
  %null = icmp eq ptr %raw, null
  br i1 %null, label %fail, label %alignit
alignit:
  %rawi = ptrtoint ptr %raw to i64
  %off = add i64 %rawi, 8
  %sum = add i64 %off, %am1
  %ov3 = icmp ult i64 %sum, %off
  br i1 %ov3, label %fail, label %alignedb
alignedb:
  %neg = xor i64 %am1, -1
  %alignedi = and i64 %sum, %neg
  %aligned = inttoptr i64 %alignedi to ptr
  %back = getelementptr i8, ptr %aligned, i64 -8
  store ptr %raw, ptr %back
  ret ptr %aligned
fail:
  call void @abort()
  unreachable
}
define internal dso_local ptr @anl_cell_alloc(i64 %size) nounwind {
entry:
  %z = icmp eq i64 %size, 0
  %sz = select i1 %z, i64 1, i64 %size
  %p = call ptr @malloc(i64 %sz)
  %n = icmp eq ptr %p, null
  br i1 %n, label %fail, label %ok
fail:
  call void @abort()
  unreachable
ok:
  ret ptr %p
}
define internal dso_local void @anl_cell_free(ptr %p) nounwind {
entry:
  %isnull = icmp eq ptr %p, null
  br i1 %isnull, label %done, label %body
body:
  call void @free(ptr %p)
  br label %done
done:
  ret void
}
define internal dso_local void @anl_obj_free(ptr %p) nounwind {
entry:
  %isnull = icmp eq ptr %p, null
  br i1 %isnull, label %done, label %body
body:
  %back = getelementptr i8, ptr %p, i64 -8
  %raw = load ptr, ptr %back
  call void @free(ptr %raw)
  br label %done
done:
  ret void
}
define internal dso_local ptr @anl_shared_alloc(i64 %size, i64 %align) nounwind {
entry:
  %toobig = icmp ugt i64 %align, 32
  br i1 %toobig, label %fail, label %checksize
checksize:
  %z = icmp eq i64 %size, 0
  %s0 = select i1 %z, i64 1, i64 %size
  %tot = add i64 %s0, 32
  %ov = icmp ult i64 %tot, %s0
  br i1 %ov, label %fail, label %ok
ok:
  %base = call ptr @anl_obj_alloc_align(i64 %tot, i64 32)
  store i64 1, ptr %base, align 8
  %p = getelementptr i8, ptr %base, i64 32
  ret ptr %p
fail:
  call void @abort()
  unreachable
}
define internal dso_local void @anl_shared_retain(ptr %p) nounwind {
entry:
  %isnull = icmp eq ptr %p, null
  br i1 %isnull, label %fail, label %ok
ok:
  %base = getelementptr i8, ptr %p, i64 -32
  %old = atomicrmw add ptr %base, i64 1 acq_rel
  %low = icmp slt i64 %old, 1
  %max = icmp eq i64 %old, 9223372036854775807
  %bad = or i1 %low, %max
  br i1 %bad, label %fail, label %done
done:
  ret void
fail:
  call void @anl_str_cleanup()
  call void @abort()
  unreachable
}
define internal dso_local ptr @anl_shared_payload(ptr %p) nounwind {
entry:
  %isnull = icmp eq ptr %p, null
  br i1 %isnull, label %fail, label %ok
ok:
  ret ptr %p
fail:
  call void @anl_str_cleanup()
  call void @abort()
  unreachable
}
define internal dso_local ptr @anl_region_open() nounwind {
entry:
  %tok = call ptr @anl_obj_alloc_align(i64 24, i64 8)
  store ptr null, ptr %tok
  %sp = getelementptr i8, ptr %tok, i64 8
  store i64 1, ptr %sp
  %hp = getelementptr i8, ptr %tok, i64 16
  store ptr null, ptr %hp
  call void @anl_str_lock_acquire()
  %old = load ptr, ptr @anl_region_tokens
  store ptr %old, ptr %tok
  store ptr %tok, ptr @anl_region_tokens
  call void @anl_str_lock_release()
  ret ptr %tok
}
define internal dso_local ptr @anl_region_push(ptr %tok, i64 %size, i64 %align, ptr %dropfn) nounwind {
entry:
  %isnull = icmp eq ptr %tok, null
  br i1 %isnull, label %fail, label %chkstate
chkstate:
  %sp = getelementptr i8, ptr %tok, i64 8
  %st = load i64, ptr %sp
  %isopen = icmp eq i64 %st, 1
  br i1 %isopen, label %chkargs, label %fail
chkargs:
  %alow = icmp ult i64 %align, 8
  %ahigh = icmp ugt i64 %align, 32
  %am1 = sub i64 %align, 1
  %pow = and i64 %align, %am1
  %np = icmp ne i64 %pow, 0
  %b1 = or i1 %alow, %ahigh
  %bad = or i1 %b1, %np
  br i1 %bad, label %fail, label %calc
calc:
  %z = icmp eq i64 %size, 0
  %s0 = select i1 %z, i64 1, i64 %size
  %tot = add i64 %s0, 32
  %ov = icmp ult i64 %tot, %s0
  br i1 %ov, label %fail, label %alloc
alloc:
  %base = call ptr @anl_obj_alloc_align(i64 %tot, i64 32)
  %hp = getelementptr i8, ptr %tok, i64 16
  %old = load ptr, ptr %hp
  store ptr %old, ptr %base
  %dp = getelementptr i8, ptr %base, i64 8
  store ptr %dropfn, ptr %dp
  store ptr %base, ptr %hp
  %payload = getelementptr i8, ptr %base, i64 32
  ret ptr %payload
fail:
  call void @anl_str_cleanup()
  call void @abort()
  unreachable
}
define internal dso_local void @anl_region_close(ptr %tok) nounwind {
entry:
  %isnull = icmp eq ptr %tok, null
  br i1 %isnull, label %fail, label %chk
chk:
  %sp = getelementptr i8, ptr %tok, i64 8
  %st = load i64, ptr %sp
  %isopen = icmp eq i64 %st, 1
  br i1 %isopen, label %ok, label %fail
ok:
  store i64 2, ptr %sp
  %hp = getelementptr i8, ptr %tok, i64 16
  %head = load ptr, ptr %hp
  store ptr null, ptr %hp
  br label %loop
loop:
  %p = phi ptr [ %head, %ok ], [ %next, %freeit ]
  %isn = icmp eq ptr %p, null
  br i1 %isn, label %done, label %body
body:
  %next = load ptr, ptr %p
  %dp = getelementptr i8, ptr %p, i64 8
  %fn = load ptr, ptr %dp
  %hasfn = icmp ne ptr %fn, null
  br i1 %hasfn, label %dropit, label %freeit
dropit:
  %payload = getelementptr i8, ptr %p, i64 32
  call void %fn(ptr %payload)
  br label %freeit
freeit:
  call void @anl_obj_free(ptr %p)
  br label %loop
done:
  ret void
fail:
  call void @anl_str_cleanup()
  call void @abort()
  unreachable
}
declare void @abort()
@.anlstr0 = private unnamed_addr constant [14 x i8] c"Hello, World!\00"
@.anlstr1 = private unnamed_addr constant [2 x i8] c"\0A\00"
declare i64 @fwrite(ptr, i64, i64, ptr)
@stdout = external global ptr
declare ptr @malloc(i64)
declare void @free(ptr)
!900000 = !{!"anl.tbaa.root"}
!900001 = !{!"anl.vec.hdr", !900000, i64 0}
!900002 = !{!"anl.vec.data", !900000, i64 0}
!900003 = !{!"anl.str.data", !900000, i64 0}
!900004 = !{!900001, !900001, i64 0}
!900005 = !{!900002, !900002, i64 0}
!900006 = !{!900003, !900003, i64 0}
!900007 = !{!"branch_weights", i32 10000, i32 1}
!900008 = !{!"anl.vec.hdrptr", !900000, i64 0}
!900009 = !{!"anl.vec.hdrlen", !900000, i64 0}
!900010 = !{!"anl.vec.hdrcap", !900000, i64 0}
!900011 = !{!900008, !900008, i64 0}
!900012 = !{!900009, !900009, i64 0}
!900013 = !{!900010, !900010, i64 0}
