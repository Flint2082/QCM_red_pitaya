%DeKabelenHetKristal2  2026-11-24 kier Heeck
% Nu 2026-11-25 ook met fase berekening

clc ; format compact;

L=1.5 ;         % [m]  kabel
v=0.6 ;         % de verkortingsfaktor
Lelek=L/v ;     % leeft naar zijn naam
f0=6e6 ;        % [Hz]
lambda=3e8/f0 ; % [m]
R0=50 ;         % [Ohm]
% Kristal zaken, elektrisch gevolg van mechanica
Rm=20 ;         % Weerstand bij resonantie 

% ******* nieuw, maak gamma @ f0 ~0, lost kabelelllende geheel op  ******
Rserie=R0-Rm;  % Serie weerstand om gamma ~ 0 te maken  
% Rserie=0 en zie bekende fase problemen meteen weer verschijnen
% ******************************************

Cm=2e-14 ; % [F]
Lm=1/((2*pi*f0)^2*Cm) ; % 0.0352 H
Q=sqrt(Lm/Cm)/Rm ;  % Q=66315
% *****
Cp=.5e-12 ; % Farad ***** Let op hoe weing invloed dit heeft *****
% *****


% Ga een plaatje van Real(Z) en imag(Z) maken
kmax=5000 ;
Zp=zeros(1,kmax) ; gamma=zeros(1,kmax) ;
deltaf=2000 ;    % Hz Het frekwentiebereik rond f0
fmin=f0-deltaf/2 ; fmax=f0+deltaf/2 ;
fwerk=fmin+(0:kmax-1)/(kmax-1)*(fmax-fmin) ;% linaire frekwentieschaal
for k=1:kmax
    Zm=Rm+2i*pi*fwerk(k)*Lm+1/(2i*pi*fwerk(k)*Cm);
    
    % **** Toevoeging van serieweerstand,blijkt nuttig
    Zm=Zm/(1+2i*pi*fwerk(k)*Cp)+Rserie ;  % Maak gamma ~0
    
    gamma(k)=(Zm-R0)/(Zm+R0) ;
    lambda=3e8/fwerk(k);        % lichtsnelheid/f
    exponent=-4i*pi*Lelek/lambda;
    Zp(k)=R0*(1+gamma(k)*exp(exponent))/(1-gamma(k)*exp(exponent));
end

% Bepaal frekwentie waabij Zp reeel is.
for k=2:kmax
    if imag(Zp(k-1))*imag(Zp(k))<=0  % tekenomslag, gezochte index
        index=k ; break ;
    end
end


figure(1); clf ; hold on ;
plot([fmin,fmax]-f0,[0,0],'k') ; % nullijn voor impedantie
plot((fwerk(index)-f0)*[1,1],[-150,150],'k') ; % Geef resonantie frekwentie aan
plot(fwerk-f0,real(Zp),'b','LineWidth',1.5) ;
plot(fwerk-f0,imag(Zp),'r','LineWidth',1.5) ;
plot(fwerk-f0,abs(gamma)*100,'k','LineWidth',1.5) ;
str=sprintf('fysieke kabellengte %1.2g    Hz+f0',L) ;
xlabel('f=f0+ Hz') ;
ylabel('Ohm') ;
grid on ;
str=sprintf('Resonantie bij f0 %+4.3f Hz\nRm+Rserie=R0  Q-faktor %1.3g\n bl real(Zp) rd imag(Zp)  zw 100*abs(gamma)',fwerk(index)-f0,Q);
title(str);

% ******************************* Fase ********************************
% De fase van Zp (50 generator) bij f0 als funktie van de kabellengte.
% Cp op realistische waarde : 5pF, maakt niet erg veel uit
% ********************************************************************
kmax=1000 ;
Zp=zeros(1,kmax) ;
Cp=5e-12 ; % Parallel kapaciteit van het kristal 5 nf geeft -3 graden  faseafwijking als Rm+Rserie=R0

Lmin=0 ; Lmax=3; % meter kabellengte
L=Lmin+(0:kmax-1)/(kmax-1)*(Lmax-Lmin) ;% linaire frekwentieschaal
Lelek=L/v ;  %verkortingsfaktor;
omega=2i*pi*f0 ;
Zm=Rm+omega*Lm+1/(omega*Cm);
Zm=Zm/(1+omega*Cp) ;  % De impedantie van het kristal bij f0
Zm=Zm+Rserie;
gamma=(Zm-R0)/(Zm+R0) ;
lambda=3e8/f0;        % lichtsnelheid/f
for k=1:kmax
    exponent=-4i*pi*Lelek(k)/lambda;
    Zp(k)=R0*(1+gamma*exp(exponent))/(1-gamma*exp(exponent));
end

figure(2); clf ; hold on ;
plot([Lmin,Lmax],[0,0],'k') ; % nullijn voor fase

fase=angle(Zp) ; % Radialen
plot(L,fase*180/pi,'b','LineWidth',1.5) ;

xlabel('Fysieke kabellengte meter') ;
ylabel('fase [garden]') ;
grid on ;
str=sprintf('Fase bij f0 als funktie van kabellengte\n  Q-faktor %1.3g   Rm+Rserie= %3.1d Ohm',Q, Rm+Rserie);
title(str);

