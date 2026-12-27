#version 440
// The AI's light (AiGlow.qml): a line round a rounded box and the light it throws outwards. Google's
// rule for Gemini's gradients, on a rim: a sharp, almost opaque front edge that spreads out and
// fades towards its tail. Build it, in this folder, with:
// qsb --glsl "100 es,300 es,120,150,330" -o aiglow.frag.qsb aiglow.frag   (Qt Shader Tools)
layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;
layout(std140, binding = 0) uniform buf {
    mat4 qt_Matrix;
    float qt_Opacity;
    float head;      // where the front edge is, 0..1 along the rim (from the top left, clockwise)
    float lit;       // how lit the whole rim is, 0 (only the light and its tail) to 1
    float radius;
    float line;      // the line's width, px
    float reach;     // how far the light gets, px
    vec2 size;       // this item, px: the box and `pad` on each side
    float pad;
    float flow;      // seconds the dots have flowed
    float inside;    // over 0: the dots in the box, this strong; 0: the light round it
    vec4 c0;
    vec4 c1;
    vec4 c2;
    vec4 c3;
};

// how far round the rim p is, 0..1, clockwise from the top left corner's end
float along(vec2 p, vec2 h, float r) {
    vec2 s = h - r;
    float q = 1.5707963 * r;
    float all = 4.0 * (s.x + s.y + q);
    vec2 a = abs(p) - s;
    float at;
    if (a.x > 0.0 && a.y > 0.0) {
        // in a corner: by the angle
        float t = atan(a.y, a.x) / 1.5707963 * q;
        if (p.x > 0.0 && p.y < 0.0) at = 2.0 * s.x + (q - t);
        else if (p.x > 0.0) at = 2.0 * s.x + q + 2.0 * s.y + t;
        else if (p.y > 0.0) at = 4.0 * s.x + 2.0 * q + 2.0 * s.y + (q - t);
        else at = 4.0 * s.x + 3.0 * q + 4.0 * s.y + t;
    } else if (a.y - r > a.x - r) {
        at = p.y < 0.0 ? p.x + s.x : 2.0 * s.x + 2.0 * q + 2.0 * s.y + (s.x - p.x);
    } else {
        at = p.x > 0.0 ? 2.0 * s.x + q + (p.y + s.y) : 4.0 * s.x + 3.0 * q + 2.0 * s.y + (s.y - p.y);
    }
    return at / all;
}

vec3 hue(float t) {
    t = fract(t) * 4.0;
    vec3 a = t < 1.0 ? c0.rgb : t < 2.0 ? c1.rgb : t < 3.0 ? c2.rgb : c3.rgb;
    vec3 b = t < 1.0 ? c1.rgb : t < 2.0 ? c2.rgb : t < 3.0 ? c3.rgb : c0.rgb;
    return mix(a, b, smoothstep(0.0, 1.0, fract(t)));
}

// The energy inside the box at p (px from its middle): x how much, y how close to a front edge.
// Ripples: each starts as a point at the left end, where the asking is, gathers, lets go and
// blossoms to the far end, where it's gone; the next is already on its way. Sharp and nearly solid
// in front, longer and softer behind the further it gets.
vec2 energyAt(vec2 p, vec2 h) {
    // (the front isn't a ruler's line: it bends as it goes)
    float away = length(p - vec2(-h.x, h.y * 0.4)) + 9.0 * sin(p.y * 0.055 + flow * 1.7) + 5.0 * sin(p.x * 0.03 - flow * 1.1);
    float all = 2.0 * length(h);
    vec2 e = vec2(lit * 0.45, 0.0);
    for (int k = 0; k < 2; k++) {
        float turn = flow / 2.6 - 0.5 * float(k);
        if (turn < 0.0) continue;
        float u = fract(turn);
        float go = u * u * u * (u * (u * 6.0 - 15.0) + 10.0);
        float tail = all * mix(0.12, 0.6, go);
        float back = go * (all + tail * 0.5) - away;
        float alive = smoothstep(0.0, 0.2, u) * (1.0 - smoothstep(0.78, 1.0, u));
        float front = smoothstep(-4.0, 5.0, back) * alive;
        float behind = clamp(1.0 - back / tail, 0.0, 1.0);
        e = max(e, vec2(front * behind * behind, front * exp(-max(back, 0.0) / 14.0)));
    }
    // quieter at the left, for the words
    return e * mix(0.35, 1.0, smoothstep(-0.7, 0.1, p.x / h.x));
}

void main() {
    vec2 p = qt_TexCoord0 * size - size * 0.5;
    vec2 h = size * 0.5 - pad;
    float r = min(radius, min(h.x, h.y) - 0.01);
    vec2 q = abs(p) - h + r;
    float d = length(max(q, 0.0)) + min(max(q.x, q.y), 0.0) - r;
    if (inside > 0.0) {
        // the ripples, as dots over a soft wash. The dots aren't a grid: a slow current carries
        // them along and bends their rows, and each one swells as a ripple's front goes through
        const float cell = 8.0;
        vec2 stream = vec2(flow * 1.3, 0.0);
        vec2 at0 = floor(p / cell - stream);
        float speck = 0.0;
        for (int j = -1; j <= 1; j++) for (int i = -1; i <= 1; i++) {
            vec2 c = (at0 + vec2(float(i), float(j)) + 0.5 + stream) * cell;
            c += cell * 0.45 * vec2(sin(c.y * 0.11 + c.x * 0.017 + flow * 0.9),
                                    sin(c.x * 0.043 - flow * 1.5 + 1.3 * sin(c.y * 0.05 + flow * 0.6)));
            float swell = 0.78 + 0.22 * sin(c.x * 0.034 + c.y * 0.07 - flow * 2.0);
            float size = 3.2 * energyAt(c, h).x * swell;
            speck = max(speck, smoothstep(0.6, -0.6, length(p - c) - size) * smoothstep(0.3, 0.9, size));
        }
        vec2 e = energyAt(p, h);
        float a = max(max(0.22 * e.x, 0.34 * e.y), 0.75 * speck) * smoothstep(0.5, -1.0, d) * inside;
        // the front edge in the second accent, the rest running through all of them behind it
        vec3 ink = mix(hue(p.x / h.x * 0.3 + p.y / h.y * 0.06 - flow * 0.12), c1.rgb, 0.7 * e.y);
        fragColor = vec4(ink * a, a) * qt_Opacity;
        return;
    }
    float s = along(p, h, r);

    // behind the front edge: 0 at it, 1 a whole turn later
    float back = fract(head - s);
    float front = smoothstep(0.0, 0.006, back);
    float tail = front * pow(1.0 - back, 1.8);
    float light = max(tail, lit);

    // tight at the front, wide at the tail
    float wide = reach * mix(0.35 + 0.65 * smoothstep(0.0, 0.4, back), 0.7, lit);
    float halo = exp(-max(d, 0.0) / (wide * 0.45)) * 0.75;
    // (gone before the item's edge, or a straight cut shows)
    halo *= 1.0 - smoothstep(pad * 0.6, pad, d);
    float edge = 1.0 - smoothstep(line - 0.5, line + 0.5, d);
    float a = clamp(max(halo, edge), 0.0, 1.0) * light;
    // nothing under the box itself, so a see-through one isn't tinted
    a *= smoothstep(-1.5, -0.5, d);
    fragColor = vec4(hue(s - head * 0.5) * a, a) * qt_Opacity;
}
