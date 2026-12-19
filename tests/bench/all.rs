fn fib(n: u32) -> u64 {
    if n < 2 { n as u64 } else { fib(n - 1) + fib(n - 2) }
}
fn gcd_u32(mut a: u32, mut b: u32) -> u32 {
    while b != 0 { let r = a % b; a = b; b = r; }
    a
}
fn array_sum(s: &[u32]) -> u64 {
    let mut total: u64 = 0;
    for &x in s { total += x as u64; }
    total
}
fn index_of(s: &str, needle: &str) -> u64 {
    match s.find(needle) { Some(i) => i as u64, None => u64::MAX }
}
fn str_once() -> u64 {
    let joined = "alpha,beta,gamma".split(',').collect::<Vec<_>>().join("-").replace('-', ":");
    joined.len() as u64
}
fn arr_once() -> u64 {
    let src = [1u32, 2, 3, 4];
    let mut dst = [0u32; 4];
    let mut total: u64 = 0;
    for i in 0..4 { dst[i] = src[i]; total += dst[i] as u64; }
    for i in 0..4 { dst[i] = 5; total += dst[i] as u64; }
    total
}
fn main() {
    let mut s1: u64 = 0;
    for i in 0..20000000u64 { s1 += i; }
    println!("{}", s1);
    let arr: [u32; 8] = [1,2,3,4,5,6,7,8];
    let mut s2: u64 = 0;
    for _ in 0..200000u64 { s2 += array_sum(&arr); }
    println!("{}", s2);
    let text = "the quick brown fox jumps over the lazy dog";
    let mut s3: u64 = 0;
    for _ in 0..200000u64 { s3 += index_of(text, "lazy"); }
    println!("{}", s3);
    let mut s4: u32 = 0;
    for i in 0..300000u32 { s4 = s4.wrapping_add(gcd_u32(143u32.wrapping_add(i), 750)); }
    println!("{}", s4);
    println!("{}", fib(28));
    let mut s5: u64 = 0;
    for _ in 0..10000u64 { s5 += str_once(); }
    println!("{}", s5);
    let mut s6: u64 = 0;
    for _ in 0..10000u64 { s6 += arr_once(); }
    println!("{}", s6);
}
