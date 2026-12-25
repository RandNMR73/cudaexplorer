// The mean height of a flock, whose birds also carry a speed and a colour.
struct Bird { var height: Double; var speed: (Double, Double, Double); var colour: (Double, Double, Double, Double) }
var birds = [Bird](repeating: Bird(height: 1, speed: (1, 2, 3), colour: (0, 0, 0, 1)), count: 200_000)
for i in 0..<birds.count { birds[i].height = Double(i % 90) }
var sum = 0.0
for k in 0..<20 { for i in 0..<birds.count { sum += birds[i].height * Double(k) } }
print(sum, birds[5].speed.0, birds[6].colour.3)
