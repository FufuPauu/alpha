from math import erf, exp, log, sqrt

import numpy as np


def _norm(value):
    return (1+erf(value/sqrt(2)))/2


def _european(spot,strike,years,volatility,rate,dividend,side):
    direction = 1 if side == "CALL" else -1
    d1 = (log(spot/strike)+(rate-dividend+volatility**2/2)*years)/(volatility*sqrt(years))
    d2 = d1-volatility*sqrt(years)
    premium = direction*(spot*exp(-dividend*years)*_norm(direction*d1)-strike*exp(-rate*years)*_norm(direction*d2))
    return max(0,premium)


def _american(spot,strike,years,volatility,rate,dividend,side,steps):
    dt = years/steps
    up = exp(volatility*sqrt(dt))
    down = 1/up
    probability = (exp((rate-dividend)*dt)-down)/(up-down)
    if not 0 < probability < 1:
        raise ValueError("El árbol no admite estos parámetros sin arbitraje.")
    direction = 1 if side=="CALL" else -1
    exponent = np.arange(steps+1)*2-steps
    prices = spot*up**exponent
    values = np.maximum(0,direction*(prices-strike))
    discount = exp(-rate*dt)
    for _ in range(steps):
        prices = prices[:-1]*up
        values = np.maximum(discount*(probability*values[1:]+(1-probability)*values[:-1]),
                            direction*(prices-strike))
    return float(values[0])


def warrant(*, spot,strike,years,volatility,rate,dividend,side,exercise,parity,fx,bid=None,ask=None):
    if bid is not None and ask is not None and bid > ask:
        raise ValueError("El bid no puede superar el ask.")
    scale = fx/parity
    engine = _european if exercise=="EUROPEAN" else lambda *args: _american(*args,steps=512)
    def value(s=spot, v=volatility):
        return engine(s,strike,years,v,rate,dividend,side)*scale
    model = value()
    h = spot*.005
    high,low = value(spot+h),value(spot-h)
    vega = (value(v=volatility*1.01)-value(v=volatility*.99))/(volatility*.02)/100
    direction = 1 if side=="CALL" else -1
    intrinsic = max(0,direction*(spot-strike))*scale
    mid = (bid+ask)/2 if bid is not None and ask is not None else None
    iv = None
    if mid is not None:
        try:
            left,right = .005,4
            if value(v=left) <= mid <= value(v=right):
                for _ in range(32):
                    candidate = (left+right)/2
                    if value(v=candidate)<mid:
                        left=candidate
                    else:
                        right=candidate
                iv=(left+right)/2
        except ValueError:
            pass
    return dict(theoretical=model,intrinsic=intrinsic,time_value=model-intrinsic,delta=(high-low)/(2*h),
                gamma=(high-2*model+low)/(h*h),vega_per_point=vega,mid=mid,implied_volatility=iv,
                spread=(ask-bid) if mid is not None else None,
                break_even=(strike+direction*ask/scale) if ask is not None else None,
                method="Black-Scholes-Merton" if exercise=="EUROPEAN" else "Cox-Ross-Rubinstein · 512 pasos",
                payoff=[dict(spot=spot*m,settlement=max(0,direction*(spot*m-strike))*scale,
                             pnl=(max(0,direction*(spot*m-strike))*scale-ask) if ask is not None else None)
                        for m in (.5,.65,.8,.9,1,1.1,1.2,1.35,1.5)])
