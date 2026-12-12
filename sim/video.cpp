#include "Vvideo_core.h"
#include "verilated.h"
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <vector>

int main(int argc,char **argv) {
    Verilated::commandArgs(argc,argv);
    Vvideo_core dut;
    const unsigned phase=argc>1 ? std::stoul(argv[1])%14 : 0;
    const unsigned frames=argc>2 ? std::stoul(argv[2]) : 2;
    if(frames<2) throw std::runtime_error("video test needs at least two frames");
    uint64_t time=0;
    bool old_pixel=false,old_vs=true,old_hs=true,old_de=false;
    unsigned vs_falls=0,hs_low=0,vs_low=0,de_run=0;
    unsigned active=0,interval=0;
    std::vector<uint32_t> image,oblique;
    auto step=[&](bool freeze=false) {
        // 63 MHz renderer / 27 MHz pixels: seven renderer clocks per
        // three pixels. Sweep pixel phase to exercise the CDC handshakes.
        const bool pixel=((time+phase)%14)>=7;
        dut.render_clk=freeze ? 0 : ((time%6)>=3);
        dut.pixel_clk=pixel; dut.eval();
        bool rising=pixel&&!old_pixel;
        old_pixel=pixel; time++;
        return rising;
    };
    auto reset=[&]() {
        dut.reset_render=1; dut.reset_pixel=1;
        for(int i=0;i<100;i++) step();
        dut.reset_render=0; dut.reset_pixel=0;
        old_vs=true; old_hs=true; old_de=false;
    };
    reset();
    while(vs_falls<frames+1) {
        if(!step()) continue;
        if(dut.deadline_error) throw std::runtime_error("unexpected display deadline failure");
        if(dut.de!=(dut.video_x<720 && dut.video_y<480)) throw std::runtime_error("video coordinate/DE alignment");
        bool expected_hs=!(dut.video_x>=736 && dut.video_x<798);
        bool expected_vs=!((dut.video_y==488 && dut.video_x>=736)||(dut.video_y>=489 && dut.video_y<494)||(dut.video_y==494 && dut.video_x<736));
        if(dut.hsync!=expected_hs || dut.vsync!=expected_vs) throw std::runtime_error("video coordinate/sync alignment");
        if(!dut.hsync) hs_low++;
        if(dut.hsync&&!old_hs) { if(hs_low!=62) throw std::runtime_error("horizontal sync width"); hs_low=0; }
        if(!dut.vsync) vs_low++;
        if(dut.vsync&&!old_vs) { if(vs_low!=5148) throw std::runtime_error("vertical sync width"); vs_low=0; }
        if(dut.de) {
            de_run++; active++;
            if(vs_falls==1) image.push_back((dut.red<<16)|(dut.green<<8)|dut.blue);
            if(vs_falls==38) oblique.push_back((dut.red<<16)|(dut.green<<8)|dut.blue);
        }
        if(!dut.de&&old_de) { if(de_run!=720) throw std::runtime_error("active line width"); de_run=0; }
        interval++;
        if(!dut.vsync&&old_vs) {
            vs_falls++;
            if(vs_falls>1 && (interval!=450450 || active!=345600)) throw std::runtime_error("frame timing");
            interval=0; active=0;
            if(frames>2 && vs_falls>1 && (vs_falls-1)%32==0)
                std::cout<<"video frame "<<(vs_falls-1)<<", worst "<<dut.max_cycles<<" cycles"<<std::endl;
        }
        old_vs=dut.vsync; old_hs=dut.hsync; old_de=dut.de;
        if(time>uint64_t(frames+2)*450450*14) throw std::runtime_error("video timeout");
    }
    auto compare_image=[](const std::vector<uint32_t>& pixels,unsigned frame) {
    std::ifstream reference("build/frame_"+std::to_string(frame)+".rgb565",std::ios::binary);
    if(!reference || pixels.size()!=720*480) throw std::runtime_error("missing renderer reference image");
    for(unsigned n=0;n<pixels.size();n++) {
        unsigned lo=reference.get(),hi=reference.get(),p=lo|(hi<<8);
        unsigned r=(p>>11)&31,g=(p>>5)&63,b=p&31;
        unsigned rgb=(((r<<3)|(r>>2))<<16)|(((g<<2)|(g>>4))<<8)|((b<<3)|(b>>2));
        if(pixels[n]!=rgb) throw std::runtime_error("scanout pixel mismatch at frame "+std::to_string(frame)+" pixel "+std::to_string(n));
    }
    };
    compare_image(image,0);
    if(frames>=38) compare_image(oblique,37);
    std::cout<<"PASS "<<frames<<" display frames, 720x480/59.94 timing, exact scanout, 63 MHz CDC phase "<<phase<<"; max "<<dut.max_cycles<<" cycles\n";
    // Starve the renderer while the independently clocked display continues.
    for(unsigned n=0;n<44000*14;n++) step(); // enter active video
    for(unsigned n=0;n<2574*14;n++) step(true);
    for(unsigned n=0;n<1716*14;n++) step();
    if(!dut.deadline_error) throw std::runtime_error("missed line did not latch error");
    reset();
    for(unsigned n=0;n<55000*14;n++) step();
    if(dut.deadline_error || !dut.geometry_ready) throw std::runtime_error("reset did not recover into active video");
    std::cout<<"PASS forced renderer starvation and reset recovery\n";
    dut.final();
}
