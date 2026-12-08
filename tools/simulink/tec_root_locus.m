function out = tec_root_locus(varargin)
%TEC_ROOT_LOCUS  Root locus of the calibration holder's TEC loop.
%
%   The loop of src/workers/tec_worker.py around the holder model of
%   tools/tec_simulator.py (the parameters of make_tec_holder.m), linearised
%   where it holds temperature T and opened at the drive:
%
%     PT100:                  L = G (Kp + Ki/s + Kd s/(5 s + 1)) H
%     PT100 + crystal for D:  L = G ((Kp + Ki/s) H e^(-0.5 s) + g Kd s/(5 s + 1))
%
%     G  drive (%) -> crystal: F'(u0) e^(-2.3 s) / ((312 s + 1)(12.2 s + 1)),
%        with F'(u0) from the holding curve at T (0.47 degC/% at 40 degC),
%        times e^(-step/2) for the sample-and-hold of the drive: a step every
%        0.5 s with the crystal pacing them, every 1 s on the PT100
%     H  crystal -> PT100: (64.5 s + 1)/((80.1 s + 1)(6.7 s + 1)); with D on the
%        crystal the PT100 reading is also 0.5 s old on average, being read
%        once a second
%     g  the crystal's scale: 1 for a profile that fits it
%
%   The delays are replaced by Pade approximants for the locus. The locus is
%   for holding at the setpoint with the crystal read: the integral band, the
%   output limit and the fallback to the PT100 while the crystal is unlocked
%   are not in it.
%
%   Usage
%     tec_root_locus                          D on the crystal, Kp 39.9, Ki 0.196, Kd 2000, at 40 degC
%     tec_root_locus('gains', 'pitaya')       the gains and source set on rp-f0ea58 now
%     tec_root_locus('gains', [53 1.06 2000])
%     tec_root_locus('source', 'pt100', 'gains', [39.9 0.196 585])
%     tec_root_locus('vary', 'kd')            the locus over Kd, Kp and Ki held (also 'kp', 'ki')
%     tec_root_locus('T', 60)                 another operating point, degC (below room: cooling)
%     tec_root_locus('crystal_scale', 1.8)    a crystal read on another crystal's profile
%     tec_root_locus('d_filter', 2)           a 2 s low-pass on the derivative instead of the PID's 5 s
%     tec_root_locus('step', 0.1)             a control step every 0.1 s instead of 0.5 s (1 s on the PT100)
%     tec_root_locus('designer', true)        also open Control System Designer on it, to drag the gain
%     out = tec_root_locus(...)               the models, the closed-loop poles and the stable range
%
%   With 'vary' 'all' (the default) the locus runs over a factor k on all three
%   gains, k = 1 being the gains given. The squares are the closed-loop poles
%   at the gains given, the diamonds where the locus crosses into the right
%   half-plane. Click a branch for the gain, damping and period at that point.

o = parse_options(varargin{:});

% The holder model: tools/tec_simulator.py PARAMS (a, c degC/%; b, d degC/%^2;
% kap 1/degC; times s; Ta degC).
q = struct('a', 0.495, 'b', 0.00067, 'c', 0.261, 'd', 0.00044, 'kap', -0.0014, ...
           't1', 312.0, 't2', 12.2, 'theta', 2.3, 'z', 64.5, 'ta', 80.1, 'tp', 6.7, ...
           'Ta', 22.2);
D_FILTER_S = o.d_filter;  % PID.D_FILTER_S (5 s), the low-pass on the derivative
PT100_S = 1.0;            % TemperatureWorker.READ_INTERVAL
CRYSTAL_STEP_S = 0.5;     % TECWorker.MIN_STEP_S: the crystal reads at ~10 Hz

[gains, source, where] = loop_settings(o);
crystal_d = strcmp(source, 'pt100_crystal_d');
if crystal_d
    step = CRYSTAL_STEP_S;
    pt100_age = PT100_S / 2;
    source_name = 'PT100 + crystal for D';
else
    step = PT100_S;
    pt100_age = 0;
    source_name = 'PT100';
end
if ~isempty(o.step)
    step = o.step;
end

% Linearised plant at the hold of T (tec_simulator.Holder.linearise).
u0 = equilibrium(q, o.T);
dT = o.T - q.Ta;
g0 = dF(q, u0) * (1 - q.kap * dT);
fb = -q.kap * F(q, u0);
s = tf('s');
G = ss(tf(g0, conv([q.t1 1], [q.t2 1]) - [0 0 fb], 'InputDelay', q.theta + step / 2));
H = ss(tf([q.z 1], conv([q.ta 1], [q.tp 1]), 'OutputDelay', pt100_age));
D = ss(s / (D_FILTER_S * s + 1));

% L = sum over the three gains of gain * path.
if crystal_d
    paths = {G * H, G * H * ss(1 / s), o.crystal_scale * G * D};
else
    paths = {G * H, G * H * ss(1 / s), G * H * D};
end
names = {'kp', 'ki', 'kd'};
labels = {'Kp (%/degC)', 'Ki (%/(degC s))', 'Kd (% s/degC)'};
L = gains(1) * paths{1} + gains(2) * paths{2} + gains(3) * paths{3};

% The open loop the locus is drawn for, K being the varied gain:
% 1 + K Lx = 0, so Lx = L for k on all gains, Lx = path / (1 + rest) for one gain.
if strcmp(o.vary, 'all')
    Lx = L;
    K0 = 1;
    klabel = 'k (all three gains times k)';
else
    i = find(strcmp(names, o.vary));
    rest = L - gains(i) * paths{i};
    Lx = paths{i} * feedback(ss(1), rest);
    K0 = gains(i);
    klabel = labels{i};
end
Lp = minreal(pade(Lx, o.pade), 1e-7, false);

% Closed-loop poles at the gains given, and the stable range of K.
pcl = rlocus(Lp, K0);
pcl = pcl(:);
scale = K0;
if scale == 0
    scale = struct('all', 1, 'kp', 40, 'ki', 0.2, 'kd', 1000).(o.vary);
end
k = unique([logspace(log10(scale) - 4, log10(scale) + 3, 1500), K0]);
k = k(k > 0);
r = rlocus(Lp, k);
[lo, hi] = stable_range(Lp, k, r, K0);
crossings = exact_crossings(Lx);

if o.report
    report(o, gains, source_name, where, u0, g0, step, klabel, K0, lo, hi, crossings, pcl, L);
end

out = struct('G', G, 'H', H, 'D', D, 'L', L, 'Lx', Lx, 'Lx_pade', Lp, 'K0', K0, ...
             'closed_loop_poles', pcl, 'stable_range', [lo hi], 'crossings', crossings, ...
             'gains', gains, 'source', source, 'T', o.T, 'holding_drive', u0, ...
             'plant_gain', g0);

if o.plot
    draw(o, Lp, k, r, K0, pcl, lo, hi, klabel, sprintf('%s, %g degC: Kp %.3g, Ki %.3g, Kd %.4g%s', ...
        source_name, o.T, gains, scale_note(o, crystal_d)));
end
if o.designer
    % Control System Designer's loop is C*plant with negative feedback, C the
    % gain dragged along the locus.
    controlSystemDesigner('rlocus', Lp, K0);
end
if nargout == 0
    clear out
end
end


% ---------------------------------------------------------------- settings

function o = parse_options(varargin)
p = inputParser;
p.FunctionName = 'tec_root_locus';
addParameter(p, 'gains', [39.9 0.196 2000]);
addParameter(p, 'source', '');
addParameter(p, 'T', 40, @(x) isscalar(x) && isfinite(x));
addParameter(p, 'vary', 'all', @(x) any(strcmpi(x, {'all', 'kp', 'ki', 'kd'})));
addParameter(p, 'crystal_scale', 1, @(x) isscalar(x) && x > 0);
addParameter(p, 'pade', 4, @(x) isscalar(x) && x >= 1);
addParameter(p, 'host', 'rp-f0ea58.local');
addParameter(p, 'd_filter', 5, @(x) isscalar(x) && x > 0);
addParameter(p, 'step', [], @(x) isempty(x) || (isscalar(x) && x >= 0));
addParameter(p, 'designer', false);
addParameter(p, 'plot', true);
addParameter(p, 'report', true);
parse(p, varargin{:});
o = p.Results;
o.vary = lower(char(o.vary));
end


function [gains, source, where] = loop_settings(o)
if ischar(o.gains) || isstring(o.gains)
    if ~strcmpi(o.gains, 'pitaya')
        error('tec_root_locus:gains', 'gains is [Kp Ki Kd] or ''pitaya''');
    end
    url = sprintf('http://%s:8000/tec', o.host);
    d = webread(url, weboptions('Timeout', 5));
    gains = [d.settings.kp d.settings.ki d.settings.kd];
    source = d.settings.source;
    where = sprintf(' (set on %s now)', o.host);
else
    gains = double(o.gains(:)');
    if numel(gains) ~= 3
        error('tec_root_locus:gains', 'gains is [Kp Ki Kd]');
    end
    source = 'pt100_crystal_d';
    where = '';
end
if ~isempty(o.source)
    source = char(o.source);
end
if ~any(strcmp(source, {'pt100', 'pt100_crystal_d'}))
    error('tec_root_locus:source', 'source is ''pt100'' or ''pt100_crystal_d'', not ''%s''', source);
end
end


function txt = scale_note(o, crystal_d)
txt = '';
if crystal_d && o.crystal_scale ~= 1
    txt = sprintf(', crystal scale %g', o.crystal_scale);
end
end


% ---------------------------------------------------------------- holder

function w = F(q, u)
if u >= 0
    w = u * (q.a - q.b * u);
else
    w = u * (q.c + q.d * u);
end
end


function g = dF(q, u)
if u >= 0
    g = q.a - 2 * q.b * u;
else
    g = q.c + 2 * q.d * u;
end
end


function u = equilibrium(q, Tc)
% The drive (%) that holds the crystal at Tc.
dT = Tc - q.Ta;
w = dT / (1 - q.kap * dT);
if w >= 0
    u = (q.a - sqrt(max(q.a^2 - 4 * q.b * w, 0))) / (2 * q.b);
else
    u = (-q.c + sqrt(max(q.c^2 + 4 * q.d * w, 0))) / (2 * q.d);
end
if abs(u) > 100
    warning('tec_root_locus:range', 'holding %g degC takes %.0f %% drive: out of reach', Tc, u);
end
end


% ---------------------------------------------------------------- stability

function [lo, hi] = stable_range(Lp, k, r, K0)
% The stretch of K around K0 over which every closed-loop pole has a negative
% real part, edges refined by bisection. lo = 0 / hi = Inf when it reaches the
% ends of k; [NaN NaN] when K0 itself is unstable.
worst = @(K) max(real(rlocus(Lp, K)));
st = max(real(r), [], 1) < 0;
i0 = find(k == K0, 1);
if ~st(i0)
    lo = NaN;
    hi = NaN;
    return
end
i = i0;
while i > 1 && st(i - 1)
    i = i - 1;
end
if i == 1
    lo = 0;
else
    lo = bisect(worst, k(i - 1), k(i));
end
i = i0;
while i < numel(k) && st(i + 1)
    i = i + 1;
end
if i == numel(k)
    hi = Inf;
else
    hi = bisect(worst, k(i), k(i + 1));
end
end


function x = bisect(f, a, b)
% Where f changes sign between a and b, f(a) and f(b) having opposite signs.
fa = f(a);
for n = 1:50
    m = sqrt(a * b);
    fm = f(m);
    if sign(fm) == sign(fa)
        a = m;
        fa = fm;
    else
        b = m;
    end
end
x = sqrt(a * b);
end


function c = exact_crossings(Lx)
% Gains at which the locus crosses the imaginary axis, from the frequency
% response with the delays themselves: where K Lx(jw) = -1. Only up to
% 1 rad/s: beyond that the model is not fitted (the PRBS went to 33 mHz) and
% the loop's 0.5-1 s steps are no longer a mere delay.
m = allmargin(Lx);
c = struct('K', m.GainMargin(:)', 'w', m.GMFrequency(:)');
keep = isfinite(c.K) & c.K > 0 & c.w > 1e-4 & c.w <= 1;
c.K = c.K(keep);
c.w = c.w(keep);
end


% ---------------------------------------------------------------- output

function report(o, gains, source_name, where, u0, g0, step, klabel, K0, lo, hi, crossings, pcl, L)
fprintf('\nTEC loop holding %g degC: %.1f %% drive, plant gain %.3f degC/%%\n', o.T, u0, g0);
fprintf('%s, Kp %.4g, Ki %.4g, Kd %.4g%s; a step every %.1f s\n', source_name, gains, where, step);
fprintf('Locus over %s, %.4g at the gains given\n', klabel, K0);
if isnan(lo)
    fprintf('  UNSTABLE at the gains given\n');
else
    if hi == Inf
        hs = 'upwards';
    else
        hs = sprintf('up to %.4g (%.2f times)', hi, hi / K0);
    end
    if lo == 0
        ls = 'from 0';
    else
        ls = sprintf('from %.4g (%.2f times)', lo, lo / K0);
    end
    fprintf('  stable %s %s\n', ls, hs);
end
if ~isempty(crossings.K)
    fprintf('  crosses the imaginary axis (exact delays, below 1 rad/s):');
    fprintf(' %.4g at %.3g rad/s (period %.0f s);', [crossings.K; crossings.w; 2 * pi ./ crossings.w]);
    fprintf('\n');
end
if strcmp(o.vary, 'all')
    m = allmargin(L);
    pm = m.PhaseMargin(isfinite(m.PhaseMargin));
    wp = m.PMFrequency(isfinite(m.PhaseMargin));
    if ~isempty(pm)
        fprintf('  phase margin %.0f deg at %.3g rad/s\n', pm(1), wp(1));
    end
end
fprintf('Closed-loop poles at the gains given, slowest first (the Pade poles left out):\n');
p = pcl(abs(pcl) < 1);
[~, j] = sort(abs(p));
p = p(j);
p = p(imag(p) >= -1e-12);
for i = 1:numel(p)
    if abs(imag(p(i))) < 1e-9
        fprintf('  %9.4f            real, time constant %.0f s\n', real(p(i)), -1 / real(p(i)));
    else
        wn = abs(p(i));
        zeta = -real(p(i)) / wn;
        fprintf('  %9.4f +- %.4fi  zeta %.2f, period %.0f s, decays with %.0f s\n', ...
                real(p(i)), imag(p(i)), zeta, 2 * pi / imag(p(i)), -1 / real(p(i)));
    end
end
fprintf('\n');
end


function draw(o, Lp, k, r, K0, pcl, lo, hi, klabel, ttl)
fig = figure('Name', 'TEC root locus', 'Position', [100 100 1250 560]);
try
    theme(fig, 'light');    % R2025a and later; the markers are black
catch
end
tl = tiledlayout(fig, 1, 2, 'TileSpacing', 'compact', 'Padding', 'compact');
title(tl, ttl, 'FontWeight', 'bold');

% The slow poles set the zoom: those within 1 rad/s, enough to show the
% slowest three with room around them.
slow = sort(abs(pcl(abs(pcl) < 1)));
rz = 2.5 * slow(min(3, numel(slow)));
rz = max(rz, 0.02);
views = {[-1.6 * rz, 0.6 * rz, -rz, rz], 'Slow poles'; [-1.0, 0.3, -0.8, 0.8], 'Wide view'};
edges = [lo hi];
edges = edges(isfinite(edges) & edges > 0);
for v = 1:2
    ax = nexttile(tl);
    hold(ax, 'on');
    box(ax, 'on');
    lim = views{v, 1};
    span = max(abs(lim));
    for zeta = [0.2 0.4 0.7]
        c = zeta;
        sn = sqrt(1 - zeta^2);
        plot(ax, [0 -10 * c], [0 10 * sn], ':', 'Color', [0.72 0.72 0.72], 'HandleVisibility', 'off');
        plot(ax, [0 -10 * c], [0 -10 * sn], ':', 'Color', [0.72 0.72 0.72], 'HandleVisibility', 'off');
        rt = 0.93 * min(abs(lim(1)) / c, abs(lim(4)) / sn);
        text(ax, -rt * c, rt * sn, sprintf('\\zeta %.1f', zeta), 'Color', [0.55 0.55 0.55], ...
             'FontSize', 8, 'HorizontalAlignment', 'left', 'VerticalAlignment', 'bottom');
    end
    xline(ax, 0, 'Color', [0.55 0.55 0.55], 'HandleVisibility', 'off');
    yline(ax, 0, 'Color', [0.55 0.55 0.55], 'HandleVisibility', 'off');
    for b = 1:size(r, 1)
        h = plot(ax, real(r(b, :)), imag(r(b, :)), '-', 'Color', [0 0.447 0.741], ...
                 'LineWidth', 1.3, 'HandleVisibility', 'off');
        rb = r(b, :);
        h.DataTipTemplate.DataTipRows(1).Label = 'Re (rad/s)';
        h.DataTipTemplate.DataTipRows(2).Label = 'Im (rad/s)';
        h.DataTipTemplate.DataTipRows(end + 1) = dataTipTextRow(strtok(klabel), k);
        h.DataTipTemplate.DataTipRows(end + 1) = dataTipTextRow('zeta', -real(rb) ./ abs(rb));
        h.DataTipTemplate.DataTipRows(end + 1) = dataTipTextRow('period (s)', 2 * pi ./ abs(imag(rb)));
    end
    plot(ax, nan, nan, '-', 'Color', [0 0.447 0.741], 'LineWidth', 1.3, 'DisplayName', ['locus over ' klabel]);
    pol = pole(Lp);
    zer = zero(Lp);
    plot(ax, real(pol), imag(pol), 'kx', 'MarkerSize', 9, 'LineWidth', 1.5, 'DisplayName', 'open-loop poles');
    plot(ax, real(zer), imag(zer), 'ko', 'MarkerSize', 7, 'LineWidth', 1.2, 'DisplayName', 'open-loop zeros');
    for e = edges
        pe = rlocus(Lp, e);
        pe = pe(abs(real(pe)) < 1e-3 * max(abs(pe), 1e-3));
        plot(ax, real(pe), imag(pe), 'd', 'MarkerSize', 8, 'MarkerFaceColor', [1 0.8 0], ...
             'MarkerEdgeColor', 'k', 'DisplayName', sprintf('onto the axis at %.4g', e));
    end
    plot(ax, real(pcl), imag(pcl), 's', 'MarkerSize', 9, 'MarkerFaceColor', [0.85 0.25 0.1], ...
         'MarkerEdgeColor', 'k', 'DisplayName', sprintf('closed loop at %.4g', K0));
    xlim(ax, lim(1:2));
    ylim(ax, lim(3:4));
    xlabel(ax, 'Re (rad/s)');
    ylabel(ax, 'Im (rad/s)');
    title(ax, views{v, 2}, 'FontWeight', 'normal');
    if v == 2
        legend(ax, 'Location', 'southwest', 'FontSize', 8);
    end
    if span < 0.1
        ax.XAxis.Exponent = 0;
        ax.YAxis.Exponent = 0;
    end
end
end
