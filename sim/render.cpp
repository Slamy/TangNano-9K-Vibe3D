#include "Vrenderer.h"
#include "verilated.h"
#include <array>
#include <algorithm>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <vector>

int main(int argc, char **argv) {
    Verilated::commandArgs(argc,argv);
    Vrenderer dut;
    auto tick=[&]() { dut.clk=0; dut.eval(); dut.clk=1; dut.eval(); };
    dut.reset=1; dut.frame_start=0; dut.line_start=0;
    for(int n=0;n<4;n++) tick();
    dut.reset=0;
    const int frames=argc>1 ? std::stoi(argv[1]) : 512;
    unsigned worst=0,setup_worst=0;
    std::vector<uint16_t> previous;
    for(int frame=0;frame<frames;frame++) {
        dut.frame_start=1; tick(); dut.frame_start=0;
        unsigned count=0;
        while(!dut.geometry_ready) {
            tick(); if(++count>85000) throw std::runtime_error("frame setup deadline");
        }
        setup_worst=std::max(setup_worst,count);
        std::vector<uint16_t> image(720*480);
        for(unsigned y=0;y<480;y++) {
            dut.line_y=y; dut.line_start=1; tick(); dut.line_start=0;
            count=0;
            while(!dut.done) {
                // Observe the write presented BEFORE its accepting edge.
                dut.clk=0; dut.eval();
                if(dut.write_valid) {
                    if(dut.write_x>=720) throw std::runtime_error("write outside scanline");
                    image[y*720+dut.write_x]=dut.write_color;
                    if(dut.write_pair) {
                        if((dut.write_x&1) || dut.write_x>=719) throw std::runtime_error("invalid paired clear");
                        image[y*720+dut.write_x+1]=dut.write_color;
                    }
                }
                dut.clk=1; dut.eval();
                if(++count>=1800) throw std::runtime_error("scanline deadline at frame "+std::to_string(frame)+" line "+std::to_string(y));
            }
            worst=std::max(worst,count);
        }
        if(image==previous) throw std::runtime_error("repeated animation frame "+std::to_string(frame));
        previous=image;
        if(frame==0 || frame==7 || frame==23 || frame==37 || frame==63 || frame==91 || frame==127 || frame==191 || frame==255) {
            std::ofstream out("build/frame_"+std::to_string(frame)+".rgb565",std::ios::binary);
            for(uint16_t pixel:image) { out.put(pixel&255); out.put(pixel>>8); }
        }
        if(frame%32==0) std::cout<<"frame "<<frame<<", worst scanline "<<worst<<" cycles"<<std::endl;
    }
    std::cout<<"PASS "<<frames<<" distinct consecutive frames; max setup "<<setup_worst<<"; max scanline "<<worst<<" cycles\n";
    dut.final();
}
