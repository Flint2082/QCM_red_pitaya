function out = tec_pid_design(varargin)
%TEC_PID_DESIGN  Design Kp and Ki of the TEC loop for a chosen Kd.
%
%   The derivative closes a loop of its own, drive -> crystal (or PT100) ->
%   Kd s/(5 s + 1) -> drive. With Kd chosen, P and I act on the plant with that
%   loop closed,
%     P = H G / (1 + g Kd D G)       D on the crystal
%     P = H G / (1 + Kd D H G)       D on the PT100
%   and are designed on it like any PI controller: here with pidtune, for a
%   crossover frequency and a phase margin, or by hand in the PID Tuner app.
%   G, H and D are tec_root_locus's (help tec_root_locus): the holder model
%   linearised at T, the sample-and-hold and the PID's derivative filter.
%
%   Usage
%     tec_pid_design                         Kd 2000 on the crystal, crossover 0.02 rad/s, 60 deg, 40 degC
%     tec_pid_design('kd', 1200, 'wc', 0.015)
%     tec_pid_design('pm', 70)
%     tec_pid_design('source', 'pt100', 'kd', 585)
%     tec_pid_design('compare', [39.9 0.196 2000])  gains to compare with; by default
%                                            those set on rp-f0ea58 now, if it answers
%     tec_pid_design('app', true)            also open the PID Tuner on P: tune Kp and Ki
%                                            by hand against the design as a baseline
%     d = tec_pid_design(...)                d.gains = [Kp Ki Kd], and the models
%
%   Prints the gains, how the design holds up with crystals read 0.6 to 1.9
%   times too large or small (on another crystal's profile), and how it goes
%   with Kd at these Kp and Ki: damping, and how much the PT100's reading noise
%   (13 mK) moves the crystal. Plots the responses to a 0.5 degC setpoint step,
%   inside the 1 degC integral band where the loop is linear, and to a heat load
%   of 1 % drive.
%
%   wc sets the speed: the PI's gain crossover, in rad/s (0.02 rad/s is a 5 min
%   period). pm the phase margin there, in degrees: 60 for little overshoot.

o = parse_options(varargin{:});
crystal_d = strcmp(o.source, 'pt100_crystal_d');
model = {'T', o.T, 'source', o.source, 'd_filter', o.d_filter, 'step', o.step, ...
         'plot', false, 'report', false};

base = tec_root_locus(model{:}, 'gains', [1 0 o.kd]);
P = d_closed_plant(base, o.kd, crystal_d, o.crystal_scale);
[C, info] = pidtune(P, 'PI', o.wc, pidtuneOptions('PhaseMargin', o.pm));
gains = [C.Kp C.Ki o.kd];

[compare, compare_name] = comparison(o);
sets = {gains, 'design'};
if ~isempty(compare)
    sets(end + 1, :) = {compare, compare_name};
end

if crystal_d
    src = 'D on the crystal';
else
    src = 'D on the PT100';
end
fprintf('\nTEC PI design at %g degC, %s, Kd %g: crossover %.3g rad/s, phase margin %g deg\n', ...
        o.T, src, o.kd, o.wc, o.pm);
fprintf('  Kp %.3g   Ki %.3g   Kd %g\n', gains);
if ~info.Stable
    fprintf('  pidtune found no stable PI for this crossover: lower wc\n');
end

fprintf('\nWith the crystal read g times its true change (D on the crystal only):\n');
fprintf('  %-26s', 'gains');
fprintf('|    g %-4.2g                   ', o.scales);
fprintf('\n');
for i = 1:size(sets, 1)
    fprintf('  %-26s', sprintf('%s %.3g/%.3g/%g', sets{i, 2}, sets{i, 1}));
    for g = o.scales
        fprintf('| %s ', row(model, base, sets{i, 1}, g, crystal_d, o));
    end
    fprintf('\n');
end
fprintf(['  k: stable up to k times all gains; z: damping of the least damped pole; then\n' ...
         '  the slowest time constant, and the crystal''s rms wander from %g mK of PT100 noise\n'], ...
        1000 * o.pt100_noise);

fprintf('\nWith Kd, at Kp %.3g and Ki %.3g:\n', gains(1:2));
fprintf('  %-7s', 'Kd');
fprintf('|    g %-4.2g                   ', o.scales);
fprintf('\n');
for kd = o.kd_scan
    fprintf('  %-7g', kd);
    for g = o.scales
        fprintf('| %s ', row(model, base, [gains(1:2) kd], g, crystal_d, o));
    end
    fprintf('\n');
end
fprintf('\nThe root locus of the design: tec_root_locus(''gains'', [%.3g %.3g %g]%s)\n\n', gains, ...
        source_arg(o));

CL = cell(size(sets, 1), 1);
for i = 1:size(sets, 1)
    CL{i} = closed_loop(base, sets{i, 1}, crystal_d, o.crystal_scale);
end
if o.plot
    draw(CL, sets, o);
end
if o.app
    pidTuner(P, C);
end

out = struct('gains', gains, 'C', C, 'info', info, 'P', P, 'G', base.G, 'H', base.H, ...
             'D', base.D, 'closed_loop', CL{1});
if nargout == 0
    clear out
end
end


% ---------------------------------------------------------------- settings

function o = parse_options(varargin)
p = inputParser;
p.FunctionName = 'tec_pid_design';
addParameter(p, 'kd', 2000, @(x) isscalar(x) && x >= 0);
addParameter(p, 'wc', 0.02, @(x) isscalar(x) && x > 0);
addParameter(p, 'pm', 60, @(x) isscalar(x) && x > 0 && x < 90);
addParameter(p, 'T', 40, @(x) isscalar(x) && isfinite(x));
addParameter(p, 'source', 'pt100_crystal_d', @(x) any(strcmp(x, {'pt100', 'pt100_crystal_d'})));
addParameter(p, 'crystal_scale', 1, @(x) isscalar(x) && x > 0);
addParameter(p, 'scales', [0.6 1 1.9]);
addParameter(p, 'kd_scan', [0 500 1000 1500 2000 2500 3000 4000]);
addParameter(p, 'd_filter', 5, @(x) isscalar(x) && x > 0);
addParameter(p, 'step', []);
addParameter(p, 'pt100_noise', 0.013, @(x) isscalar(x) && x >= 0);
addParameter(p, 'compare', 'pitaya');
addParameter(p, 'host', 'rp-f0ea58.local');
addParameter(p, 'app', false);
addParameter(p, 'plot', true);
parse(p, varargin{:});
o = p.Results;
o.source = char(o.source);
end


function [gains, name] = comparison(o)
gains = [];
name = '';
if isempty(o.compare)
    return
end
if ischar(o.compare) || isstring(o.compare)
    try
        d = webread(sprintf('http://%s:8000/tec', o.host), weboptions('Timeout', 6));
        gains = [d.settings.kp d.settings.ki d.settings.kd];
        name = 'Pitaya';
        if ~strcmp(d.settings.source, o.source)
            fprintf('(the Pitaya runs %s; its gains are compared on %s)\n', d.settings.source, o.source);
        end
    catch
        fprintf('(no gains from %s to compare with)\n', o.host);
    end
else
    gains = double(o.compare(:)');
    name = 'compare';
end
end


function arg = source_arg(o)
arg = '';
if ~strcmp(o.source, 'pt100_crystal_d')
    arg = sprintf(', ''source'', ''%s''', o.source);
end
end


function txt = row(model, base, gains, g, crystal_d, o)
if ~crystal_d
    g = 1;   % the crystal's scale only enters with D on the crystal
end
a = tec_root_locus(model{:}, 'gains', gains, 'crystal_scale', g);
txt = summary(a, closed_loop(base, gains, crystal_d, g), o);
end


% ---------------------------------------------------------------- loop

function P = d_closed_plant(base, kd, crystal_d, g)
% What P and I act on: drive -> PT100 with the derivative's loop closed.
if crystal_d
    P = feedback(base.G, g * kd * base.D) * base.H;
else
    P = feedback(base.G * base.H, kd * base.D);
end
end


function CL = closed_loop(base, gains, crystal_d, g)
% Setpoint r (degC), heat load w (% drive) and PT100 reading noise n (degC)
% to the PT100, the crystal and the drive:
% u = (Kp + Ki/s)(r - PT100 reading) - Kd D(s) (crystal or PT100 reading).
G = base.G;   G.InputName = 'up';  G.OutputName = 'yc';
H = base.H;   H.InputName = 'yc';  H.OutputName = 'yp';
Cpi = ss(pid(gains(1), gains(2)));  Cpi.InputName = 'e';  Cpi.OutputName = 'ui';
if crystal_d
    Dk = ss(g * gains(3) * base.D);  Dk.InputName = 'yc';
else
    Dk = ss(gains(3) * base.D);      Dk.InputName = 'ypn';
end
Dk.OutputName = 'ud';
CL = connect(G, H, Cpi, Dk, sumblk('ypn = yp + n'), sumblk('e = r - ypn'), ...
             sumblk('u = ui - ud'), sumblk('up = u + w'), {'r', 'w', 'n'}, {'yp', 'yc', 'u'});
end


function txt = summary(a, CL, o)
% Stable range, least damping, slowest time constant, and the crystal's rms
% wander from the PT100's reading noise (white, o.pt100_noise rms per 1 s
% reading: a two-sided density of noise^2 * 1 s).
p = a.closed_loop_poles(abs(a.closed_loop_poles) < 1);
if isnan(a.stable_range(1))
    txt = sprintf('%-27s', 'UNSTABLE');
    return
end
zeta = min(-real(p) ./ abs(p));
nc = o.pt100_noise * sqrt(1.0) * norm(pade(CL('yc', 'n'), 4), 2);
txt = sprintf('k<%-4.2g z %.2f %4.0f s %4.1f mK', a.stable_range(2), zeta, -1 / max(real(p)), 1000 * nc);
end


% ---------------------------------------------------------------- plot

function draw(CL, sets, o)
fig = figure('Name', 'TEC PI design', 'Position', [120 120 1250 420]);
try
    theme(fig, 'light');
catch
end
tl = tiledlayout(fig, 1, 3, 'TileSpacing', 'compact', 'Padding', 'compact');
title(tl, sprintf('TEC loop at %g degC: design Kp %.3g, Ki %.3g, Kd %g (crossover %.3g rad/s, %g deg)', ...
      o.T, sets{1, 1}, o.wc, o.pm), 'FontWeight', 'bold');
t = (0:1:1200)';
colors = [0 0.447 0.741; 0.85 0.33 0.1; 0.47 0.67 0.19];
axs = gobjects(3, 1);
for k = 1:3
    axs(k) = nexttile(tl);
    hold(axs(k), 'on');
    grid(axs(k), 'on');
    box(axs(k), 'on');
end
for i = 1:numel(CL)
    c = colors(i, :);
    name = sprintf('%s %.3g/%.3g/%g', sets{i, 2}, sets{i, 1});
    yr = step(CL{i}(:, 'r'), t) * 0.5;
    yw = step(CL{i}(:, 'w'), t) * 1.0;
    plot(axs(1), t / 60, 1000 * yr(:, 1), '-', 'Color', c, 'LineWidth', 1.4, 'DisplayName', [name ', PT100']);
    plot(axs(1), t / 60, 1000 * yr(:, 2), '--', 'Color', c, 'LineWidth', 1.0, 'DisplayName', [name ', crystal']);
    plot(axs(2), t / 60, yr(:, 3), '-', 'Color', c, 'LineWidth', 1.4, 'DisplayName', name);
    plot(axs(3), t / 60, 1000 * yw(:, 2), '-', 'Color', c, 'LineWidth', 1.4, 'DisplayName', [name ', crystal']);
    plot(axs(3), t / 60, 1000 * yw(:, 1), ':', 'Color', c, 'LineWidth', 1.0, 'DisplayName', [name ', PT100']);
end
yline(axs(1), 500, 'Color', [0.5 0.5 0.5], 'HandleVisibility', 'off');
title(axs(1), 'Setpoint step of 0.5 degC', 'FontWeight', 'normal');
ylabel(axs(1), 'change (mK)');
title(axs(2), 'Drive for that step', 'FontWeight', 'normal');
ylabel(axs(2), 'change in drive (%)');
title(axs(3), 'Heat load of 1 % drive', 'FontWeight', 'normal');
ylabel(axs(3), 'change (mK)');
for k = 1:3
    xlabel(axs(k), 'time (min)');
    xlim(axs(k), [0 t(end) / 60]);
end
legend(axs(1), 'Location', 'southeast', 'FontSize', 8);
legend(axs(3), 'Location', 'northeast', 'FontSize', 8);
end
