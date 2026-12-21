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
  call void @anl_str_lock_release()
  br label %loop
loop:
  %p = phi ptr [ %h, %entry ], [ %next, %body ]
  %isnull = icmp eq ptr %p, null
  br i1 %isnull, label %done, label %body
body:
  %next = load ptr, ptr %p
  call void @free(ptr %p)
  br label %loop
done:
  ret void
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
  call void @free(ptr %p)
  ret void
}
define internal dso_local ptr @anl_shared_alloc(i64 %size) nounwind {
entry:
  %tot = add i64 %size, 8
  %base = call ptr @anl_cell_alloc(i64 %tot)
  store i64 1, ptr %base
  %p = getelementptr i8, ptr %base, i64 8
  ret ptr %p
}
define internal dso_local void @anl_shared_retain(ptr %p) nounwind {
entry:
  %base = getelementptr i8, ptr %p, i64 -8
  %c = load i64, ptr %base
  %c2 = add i64 %c, 1
  store i64 %c2, ptr %base
  ret void
}
define internal dso_local void @anl_shared_release(ptr %p) nounwind {
entry:
  %base = getelementptr i8, ptr %p, i64 -8
  %c = load i64, ptr %base
  %c2 = sub i64 %c, 1
  store i64 %c2, ptr %base
  %z = icmp sle i64 %c2, 0
  br i1 %z, label %freeit, label %done
freeit:
  call void @anl_cell_free(ptr %base)
  br label %done
done:
  ret void
}
define internal dso_local ptr @anl_region_push(ptr %headp, i64 %size) nounwind {
entry:
  %tot = add i64 %size, 16
  %base = call ptr @anl_cell_alloc(i64 %tot)
  %old = load ptr, ptr %headp
  store ptr %old, ptr %base
  store ptr %base, ptr %headp
  %p = getelementptr i8, ptr %base, i64 16
  ret ptr %p
}
define internal dso_local void @anl_region_free_slot(ptr %headp) nounwind {
entry:
  %head = load ptr, ptr %headp
  br label %loop
loop:
  %p = phi ptr [ %head, %entry ], [ %next, %body ]
  %isn = icmp eq ptr %p, null
  br i1 %isn, label %done, label %body
body:
  %next = load ptr, ptr %p
  call void @anl_cell_free(ptr %p)
  br label %loop
done:
  store ptr null, ptr %headp
  ret void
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
