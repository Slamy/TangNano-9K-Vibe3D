#include "Vhdmi_tx.h"
#include "verilated.h"
#include <array>
#include <cstdint>
#include <iostream>
#include <stdexcept>

static void require(bool ok,const char* message) {
    if(!ok) throw std::runtime_error(message);
}
static int control(unsigned symbol) {
    switch(symbol) {
        case 0x354:return 0; case 0x0ab:return 1;
        case 0x154:return 2; case 0x2ab:return 3;
        default:return -1;
    }
}
static int terc(unsigned symbol) {
    static const std::array<unsigned,16> table={
        0x29c,0x263,0x2e4,0x2e2,0x171,0x11e,0x18e,0x13c,
        0x2cc,0x139,0x19c,0x2c6,0x28e,0x271,0x163,0x2c3};
    for(unsigned n=0;n<16;n++) if(table[n]==symbol) return n;
    throw std::runtime_error("invalid TERC4 symbol");
}
static unsigned video(unsigned symbol) {
    unsigned qm=(symbol&255)^((symbol&512) ? 255 : 0),result=qm&1;
    for(unsigned bit=1;bit<8;bit++)
        result|=((((qm>>bit)^(qm>>(bit-1)))&1)^(!(symbol&256)))<<bit;
    return result;
}
// Independent polynomial long division, MSB-oriented with G(x)=0x1c1.
// Transmitted codeword bits arrive least significant bit first.
static bool bch_valid(uint64_t code,unsigned bits) {
    unsigned residue=0;
    for(unsigned bit=0;bit<bits;bit++) {
        residue=(residue<<1)|((code>>bit)&1);
        if(residue&256) residue^=0x1c1;
    }
    return residue==0;
}
int main(int argc,char** argv) {
    Verilated::commandArgs(argc,argv);
    Vhdmi_tx dut;
    auto tick=[&]() { dut.clk=0; dut.eval(); dut.clk=1; dut.eval(); };
    dut.reset=1; dut.de=0; dut.x=0; dut.y=480;
    dut.hsync=1; dut.vsync=1; dut.red=0; dut.green=0; dut.blue=0;
    tick(); tick(); dut.reset=0;
    enum State {CONTROL,VIDEO_GUARD,VIDEO,DATA_GUARD,DATA,DATA_TRAIL};
    State state=CONTROL;
    unsigned controls=0,video_pre=0,data_pre=0,guard=0,pixel=0,packet=0;
    unsigned packets=0,lines=0;
    uint32_t header=0;
    std::array<uint64_t,4> sub={};
    // Start in vertical blank, as the real core does, then receive two frames.
    for(unsigned row=480;row<480+45+2*525;row++) {
        const unsigned y=row%525;
        for(unsigned x=0;x<858;x++) {
            dut.x=x; dut.y=y; dut.de=x<720 && y<480;
            dut.hsync=!(x>=736 && x<798);
            dut.vsync=!((y==488 && x>=736)||(y>=489 && y<494)||(y==494 && x<736));
            dut.red=(x+y)&255; dut.green=(3*x+y)&255; dut.blue=(x^y)&255;
            tick();
            unsigned b=dut.blue_word,g=dut.green_word,r=dut.red_word;
            unsigned sync=(dut.vsync<<1)|dut.hsync;
            auto video_guard=[&]() {require(b==0x2cc && g==0x133 && r==0x2cc,"video guard band");};
            auto data_guard=[&]() {require(unsigned(terc(b))==(12|sync) && g==0x133 && r==0x133,"data guard band/sync");};
            switch(state) {
                case CONTROL:
                    if(control(b)>=0) {
                        require(unsigned(control(b))==sync,"control sync alignment");
                        require(control(g)>=0 && control(r)>=0,"invalid control period");
                        controls++;
                        video_pre=control(g)==1 && control(r)==0 ? video_pre+1 : 0;
                        data_pre=control(g)==1 && control(r)==1 ? data_pre+1 : 0;
                    } else {
                        require(controls>=12,"control period shorter than twelve symbols");
                        if(video_pre==8) {video_guard(); state=VIDEO_GUARD;}
                        else {require(data_pre==8,"missing eight-symbol preamble"); data_guard(); state=DATA_GUARD;}
                        guard=1; controls=0; video_pre=0; data_pre=0;
                    }
                    break;
                case VIDEO_GUARD:
                    video_guard();
                    if(++guard==2) {state=VIDEO; pixel=0;}
                    break;
                case VIDEO:
                    require(dut.de && x==pixel,"video data/coordinate alignment");
                    require(video(b)==dut.blue && video(g)==dut.green && video(r)==dut.red,"decoded RGB mismatch");
                    if(++pixel==720) {lines++; state=CONTROL;}
                    break;
                case DATA_GUARD:
                    data_guard();
                    if(++guard==2) {state=DATA; packet=0; header=0; sub.fill(0);}
                    break;
                case DATA: {
                    require(!dut.de,"data island overlaps active video");
                    unsigned bn=terc(b),gn=terc(g),rn=terc(r);
                    require((bn&3)==sync && (bn&8),"packet sync/framing bit");
                    header|=((bn>>2)&1)<<packet;
                    for(unsigned s=0;s<4;s++) {
                        sub[s]|=uint64_t((gn>>s)&1)<<(2*packet);
                        sub[s]|=uint64_t((rn>>s)&1)<<(2*packet+1);
                    }
                    if(++packet==32) {
                        require(bch_valid(header,32),"header BCH");
                        for(auto code:sub) require(bch_valid(code,64),"subpacket BCH");
                        require((header&0xffffff)==0x0d0282,"AVI type/version/length");
                        std::array<unsigned,28> bytes={};
                        for(unsigned n=0;n<28;n++) bytes[n]=(sub[n/7]>>(8*(n%7)))&255;
                        unsigned checksum=0x82+2+13;
                        for(unsigned n=0;n<14;n++) checksum+=bytes[n];
                        require((checksum&255)==0,"AVI checksum");
                        require((bytes[1]>>5)==0 && (bytes[1]&16),"RGB/active-format flags");
                        require(((bytes[2]>>4)&3)==2 && (bytes[2]&15)==8,"16:9 picture/active aspect");
                        require(((bytes[3]>>2)&3)==2,"full RGB quantization flag");
                        require(bytes[4]==3 && (bytes[5]&15)==0,"VIC 3 / no pixel repetition");
                        packets++; state=DATA_TRAIL; guard=0;
                    }
                    break;
                }
                case DATA_TRAIL:
                    data_guard();
                    if(++guard==2) state=CONTROL;
                    break;
            }
        }
    }
    require(packets==3 && lines==960,"AVI cadence / video-line count");
    std::cout<<"PASS HDMI receiver: 960 RGB lines, video/data preambles and guards, three AVI packets, checksum/BCH, VIC 3 and 16:9 flags\n";
    dut.final();
}
