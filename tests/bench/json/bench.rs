use std::fs;
struct P<'a> { s: &'a [u8], i: usize, depth: usize }
fn ws(p: &mut P) { while p.i < p.s.len() && matches!(p.s[p.i], b' '|b'\n'|b'\r'|b'\t') { p.i += 1; } }
fn hexc(c: u8) -> bool { c.is_ascii_digit() || (b'a'..=b'f').contains(&c) || (b'A'..=b'F').contains(&c) }
fn pstr(p: &mut P) -> bool {
    if p.i >= p.s.len() || p.s[p.i] != b'"' { return false; }
    p.i += 1;
    while p.i < p.s.len() {
        let c = p.s[p.i]; p.i += 1;
        if c == b'"' { return true; }
        if c < 0x20 { return false; }
        if c == b'\\' {
            if p.i >= p.s.len() { return false; }
            let e = p.s[p.i]; p.i += 1;
            if e == b'u' {
                for _ in 0..4 { if p.i >= p.s.len() || !hexc(p.s[p.i]) { return false; } p.i += 1; }
            } else if !b"\"\\/bfnrt".contains(&e) { return false; }
        }
    }
    false
}
fn pnum(p: &mut P) -> bool {
    if p.i < p.s.len() && p.s[p.i] == b'-' { p.i += 1; }
    if p.i >= p.s.len() { return false; }
    if p.s[p.i] == b'0' { p.i += 1; if p.i<p.s.len() && p.s[p.i].is_ascii_digit() { return false; } }
    else if p.s[p.i].is_ascii_digit() { while p.i<p.s.len() && p.s[p.i].is_ascii_digit() { p.i += 1; } }
    else { return false; }
    if p.i<p.s.len() && p.s[p.i]==b'.' { p.i+=1; if p.i>=p.s.len()||!p.s[p.i].is_ascii_digit() { return false; } while p.i<p.s.len()&&p.s[p.i].is_ascii_digit() { p.i+=1; } }
    if p.i<p.s.len() && matches!(p.s[p.i], b'e'|b'E') { p.i+=1; if p.i<p.s.len() && matches!(p.s[p.i], b'+'|b'-') { p.i+=1; } if p.i>=p.s.len()||!p.s[p.i].is_ascii_digit() { return false; } while p.i<p.s.len()&&p.s[p.i].is_ascii_digit() { p.i+=1; } }
    true
}
fn lit(p: &mut P, l: &[u8]) -> bool { if p.i+l.len()>p.s.len() || &p.s[p.i..p.i+l.len()] != l { return false; } p.i += l.len(); true }
fn val(p: &mut P) -> bool {
    if p.depth > 256 { return false; } p.depth += 1; ws(p);
    if p.i >= p.s.len() { p.depth -= 1; return false; }
    let c = p.s[p.i];
    let ok = if c==b'"' { pstr(p) } else if c==b'{' { pobj(p) } else if c==b'[' { parr(p) }
        else if c==b'-' || c.is_ascii_digit() { pnum(p) } else if c==b't' { lit(p,b"true") }
        else if c==b'f' { lit(p,b"false") } else if c==b'n' { lit(p,b"null") } else { false };
    p.depth -= 1; ok
}
fn parr(p: &mut P) -> bool {
    p.i += 1; ws(p); if p.i<p.s.len() && p.s[p.i]==b']' { p.i+=1; return true; }
    loop { if !val(p) { return false; } ws(p); if p.i>=p.s.len() { return false; } let c=p.s[p.i]; p.i+=1; if c==b']' { return true; } if c!=b',' { return false; } ws(p); }
}
fn pobj(p: &mut P) -> bool {
    p.i += 1; ws(p); if p.i<p.s.len() && p.s[p.i]==b'}' { p.i+=1; return true; }
    loop { if p.i>=p.s.len() || p.s[p.i]!=b'"' || !pstr(p) { return false; } ws(p); if p.i>=p.s.len() || p.s[p.i]!=b':' { return false; } p.i+=1; ws(p); if !val(p) { return false; } ws(p); if p.i>=p.s.len() { return false; } let c=p.s[p.i]; p.i+=1; if c==b'}' { return true; } if c!=b',' { return false; } ws(p); }
}
fn main() {
    let data = fs::read("build/json_bench.json").expect("read");
    let mut ok = 0u32; let mut p = P { s: &data, i: 0, depth: 0 }; ws(&mut p);
    let good = val(&mut p) && { ws(&mut p); p.i == p.s.len() };
    if good { for _ in 0..100 { let mut q = P { s: &data, i: 0, depth: 0 }; ws(&mut q); if val(&mut q) { ws(&mut q); if q.i == q.s.len() { ok += 1; } } } }
    println!("{}\n{}", ok, data.len());
}
