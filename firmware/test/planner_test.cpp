// Runs the board's own planner on this computer: every step it would send is timed and checked.
//   planner_test < moves        one move a line: X Y Z feed(mm/s), in mm; first line is the start position
#include "../src/motion/planner.h"
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <vector>

int main(int argc, char** argv) {
    int stop_after = argc > 1 ? atoi(argv[1]) : 0;          // ask for a stop after this many moves
    PlannerLimits limits = {{160, 160, 800}, {100, 100, 5}, {1000, 1000, 250}, 0.05f};
    planner.init(limits);
    if (argc > 2) planner.set_z(atof(argv[2]), 250 * atof(argv[2]) / 5);   // as M203 Z does
    std::vector<std::vector<float>> moves;
    float x, y, z, f;
    while (scanf("%f %f %f %f", &x, &y, &z, &f) == 4) moves.push_back({x, y, z, f});
    long at[3];
    for (int i = 0; i < 3; i++) at[i] = lroundf(moves[0][i] * limits.steps_per_mm[i]);
    planner.set_position(at);

    size_t next = 1;
    double now = 0, worst_jump = 0, off = 0, top = 0, path = 0;
    double px = moves[0][0], py = moves[0][1], vx = 0, vy = 0, window = 0;
    const double WINDOW = 0.004;
    size_t near = 0;
    long events = 0;
    std::vector<long> ends;                                  // step events done when each move ends
    for (size_t k = 1; k < moves.size(); k++) {
        long most = 0;
        for (int i = 0; i < 3; i++)
            most = std::max(most, labs(lroundf(moves[k][i] * limits.steps_per_mm[i]) - lroundf(moves[k - 1][i] * limits.steps_per_mm[i])));
        ends.push_back((ends.empty() ? 0 : ends.back()) + most);
    }
    long steps = 0;
    double pace = 0;                                         // seconds between the last two steps, in the events of the busiest axis
    bool asked = false;
    while (next < moves.size() || !planner.idle()) {
        while (next < moves.size() && !planner.full() && !asked) { planner.line_to(moves[next].data(), moves[next][3]); next++; }
        if (stop_after && (int)next > stop_after && !asked) { planner.stop(); asked = true; }
        if (asked && planner.stopped()) break;
        planner.release();
        uint8_t s, d;
        uint16_t wait = planner.tick(s, d);
        long p[3];
        planner.get_position(p);
        if (s) steps++;
        double dt = wait / 2e6;
        if (s && asked) pace = dt;
        now += dt; window += dt;
        if (window >= WINDOW) {                              // speed over 4 ms, and how fast it changes
            double nx = p[0] / 160.0, ny = p[1] / 160.0;
            double ux = (nx - px) / window, uy = (ny - py) / window;
            worst_jump = std::max(worst_jump, std::hypot(ux - vx, uy - vy));
            top = std::max(top, std::hypot(ux, uy));
            path += std::hypot(nx - px, ny - py);
            px = nx; py = ny; vx = ux; vy = uy; window = 0;
        }
        if (s) {                                             // distance from the drawn line
            while (near + 1 < ends.size() && events >= ends[near]) near++;
            events++;
            double qx = p[0] / 160.0, qy = p[1] / 160.0, ax = moves[near][0], ay = moves[near][1];
            double bx = moves[near + 1][0] - ax, by = moves[near + 1][1] - ay, l = bx * bx + by * by;
            double t = l > 0 ? std::fmax(0, std::fmin(1, ((qx - ax) * bx + (qy - ay) * by) / l)) : 0;
            double best = std::hypot(qx - ax - t * bx, qy - ay - t * by);
            off = std::max(off, best);
        }
        if (now > 36000) { printf("never finished\n"); return 1; }
    }
    long p[3];
    planner.get_position(p);
    bool exact = asked;
    if (!asked) { exact = true; for (int i = 0; i < 3; i++) exact &= p[i] == lroundf(moves.back()[i] * limits.steps_per_mm[i]); }
    printf("seconds %.2f path_mm %.1f mean_mm_s %.1f top_mm_s %.1f worst_speed_jump_mm_s %.1f off_path_mm %.4f end_exact %d steps %ld\n",
           now, path, path / now, top, worst_jump, off, exact, steps);
    // A stop must brake, not break off: the last step of it may go at no more than 4 mm/s.
    if (asked) printf("stopped from full writing speed; the last step went at %.1f mm/s\n", 1 / pace / 160);
    return exact && off < 0.02 && (!asked || 1 / pace / 160 < 4) ? 0 : 1;
}
