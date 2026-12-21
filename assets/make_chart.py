import matplotlib; matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib import font_manager
crypto=[(8.5,1.89),(9.5,2.19),(10.5,1.75),(11.5,1.14),(12.5,1.43),(13.5,2.65),(14.5,2.60),(15.5,3.07),(16.5,3.01),(17.5,2.46),(18.31,1.97),(18.83,2.46),(19.5,1.17),(20.5,0.62),(21.15,0.22)]
ctl=[(8.5,1.35),(9.5,1.19),(10.5,1.06),(11.5,1.42),(12.5,1.28),(13.5,1.20),(14.5,1.21),(15.5,1.42),(16.5,0.90),(17.5,1.18),(18.5,1.03),(19.5,1.02),(20.5,0.88),(21.15,0.74)]
BLUE,ORANGE,TXT,SUB='#257de0','#f47230','#191919','#666666'
plt.rcParams.update({'font.family':'DejaVu Sans','font.size':12})
fig,ax=plt.subplots(figsize=(10,5.6),dpi=200)
ax.plot(*zip(*crypto),color=BLUE,lw=2.2,marker='o',ms=5,zorder=3)
ax.plot(*zip(*ctl),color=ORANGE,lw=2.2,marker='o',ms=5,zorder=3)
for x,lab in [(14.25,'new matching engine\n(Dec 14)'),(18.625,'taker delay\n150 -> 100 ms (Dec 18)')]:
    ax.axvline(x,color='#b0b0b0',lw=1,ls=(0,(4,3)),zorder=1)
    ax.text(x+0.08,3.32,lab,color=SUB,fontsize=10,va='top')
ax.text(21.3,0.22,'crypto 15m',color=TXT,fontsize=10.5,va='center')
ax.text(21.3,0.78,'control',color=TXT,fontsize=10.5,va='center')

ax.set_xlim(8,22.4); ax.set_ylim(0,3.4)
ax.set_xticks([8.5+i for i in range(13)]+[21.15]); ax.set_xticklabels([f'Dec {8+i}' for i in range(13)]+['21'],fontsize=9.5,color=SUB)
ax.set_xticklabels([f'{8+i}' for i in range(13)]+['21*'],fontsize=10,color=SUB)
ax.set_xlabel('December 2026 (UTC, *Dec 21 through 07:00)',color=SUB,fontsize=10)
ax.set_ylabel('cents per share',color=SUB,fontsize=10.5)
ax.grid(axis='y',color='#e6e6e6',lw=0.8); ax.set_axisbelow(True)
for s in ['top','right','left']: ax.spines[s].set_visible(False)
ax.spines['bottom'].set_color('#cccccc'); ax.tick_params(colors=SUB,length=0)
fig.text(0.06,0.955,'What takers pay on Polymarket (effective half-spread, size-weighted)',fontsize=14.5,weight='bold',color=TXT)
fig.text(0.06,0.905,'1.39M taker trades, Dec 8-21. Crypto 15m: 2.7c in the NEX week, 1.0c after the delay cut. Control barely moved.',fontsize=10.5,color=SUB)

fig.subplots_adjust(left=0.07,right=0.98,top=0.85,bottom=0.12)
fig.savefig('assets/taker_cost.png',facecolor='white')
