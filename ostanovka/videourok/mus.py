import numpy as np, sys
from scipy.io import wavfile
from scipy.signal import fftconvolve, butter, sosfilt
SR=44100; DUR=float(sys.argv[2]); N=int(SR*DUR); rng=np.random.default_rng(3)
out=np.zeros((N,2))
def hz(m): return 440*2**((m-69)/12)
def put(t0,x,g,pan=0):
    i=int(t0*SR); x=x[:max(0,N-i)]*g
    out[i:i+len(x),0]+=x*np.cos((pan+1)*np.pi/4)*1.41; out[i:i+len(x),1]+=x*np.sin((pan+1)*np.pi/4)*1.41
def pad(f,d):
    t=np.arange(int(d*SR))/SR; x=sum(np.sin(2*np.pi*f*(1+e)*t+p) for e,p in [(0,0),(.003,1),(-.003,2)])/3
    return x*np.minimum(1,t/2)*np.minimum(1,(d-t)/2)
def key(f):
    t=np.arange(int(2.5*SR))/SR
    return (np.sin(2*np.pi*f*t)+.4*np.sin(4*np.pi*f*t)*np.exp(-t*3))*np.exp(-t*1.8)*np.minimum(1,t/.005)
B=60/72; BAR=4*B
prog=[[45,52,60,64],[41,48,57,60],[48,55,64,67],[43,50,59,62]]
melody=[0,2,1,3,2,1,0,1]
k=0
for b in range(int(DUR/BAR)+1):
    t0=b*BAR; ch=prog[b%4]
    for m in ch[1:]: put(t0,pad(hz(m),BAR+2),.05,pan=(m%3-1)*.4)
    put(t0,pad(hz(ch[0]-12),BAR+1),.06)
    for j in range(4):
        m=ch[1+melody[(b*4+j)%8]%3]+12
        if rng.random()<.8: put(t0+j*B+(.0 if j%2==0 else .02),key(hz(m)),.06,pan=rng.uniform(-.5,.5))
ir=rng.standard_normal(int(2.5*SR))*np.exp(-np.arange(int(2.5*SR))/SR*2.8); ir=sosfilt(butter(2,5000,fs=SR,output='sos'),ir); ir/=np.sqrt((ir**2).sum())
for c in range(2): out[:,c]=out[:,c]*.7+fftconvolve(out[:,c],np.roll(ir,c*50))[:N]*.9
fi=int(2*SR); out[:fi]*=np.linspace(0,1,fi)[:,None]; fo=int(4*SR); out[-fo:]*=np.linspace(1,0,fo)[:,None]
out/=np.abs(out).max()/0.8
wavfile.write(sys.argv[1],SR,(out*32767).astype(np.int16)); print('ok')
