// The mean height of points that carry a colour and a normal as well.
struct Point { height: f64, normal: [f64; 3], colour: [f32; 4], id: u32 }
const POINTS: usize = 300_000;
fn main() {
    let mut points: Vec<Point> = Vec::with_capacity(POINTS);
    for i in 0..POINTS { points.push(Point { height: (i % 100) as f64, normal: [0.0, 0.0, 1.0], colour: [0.5; 4], id: i as u32 }); }
    let mut sum = 0.0;
    for k in 0..12 { for p in points.iter_mut() { sum += p.height; p.height += k as f64; } }
    println!("{} {} {} {}", sum, points[7].id, points[7].normal[2], points[7].colour[0]);
}
