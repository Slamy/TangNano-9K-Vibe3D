#include "Vserial_harness.h"
#include "verilated.h"
#include <algorithm>
#include <cstdint>
#include <deque>
#include <fstream>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

static void require(bool condition,const std::string& message) { if(!condition) throw std::runtime_error(message); }
static uint16_t crc16(const std::vector<uint8_t>& data,size_t length) {
    uint16_t crc=65535;
    for(size_t n=0;n<length;n++) { crc^=uint16_t(data[n])<<8; for(int j=0;j<8;j++) crc=crc&32768 ? (crc<<1)^0x1021 : crc<<1; }
    return crc;
}
static std::vector<uint8_t> decode(const std::vector<uint8_t>& data) {
    std::vector<uint8_t> raw;
    size_t i=0;
    while(i<data.size()) {
        unsigned code=data[i++]; require(code && i+code-1<=data.size(),"response COBS");
        for(unsigned j=1;j<code;j++) raw.push_back(data[i++]);
        if(code<255 && i<data.size()) raw.push_back(0);
    }
    require(raw.size()>=8,"short response");
    require(raw[0]==1 && raw.size()==size_t(raw[4]+256*raw[5]+8),"response header");
    require(crc16(raw,raw.size()-2)==(raw[raw.size()-2]+256*raw.back()),"response CRC");
    return raw;
}
int main(int argc,char** argv) {
    Verilated::commandArgs(argc,argv);
    Vserial_harness dut;
    uint64_t time=0;
    const unsigned phase=argc>1 ? std::stoul(argv[1])%14 : 0;
    bool old_render=false,old_pixel=false,freeze_render=false,allow_fault=false;
    int rx_phase=-1,rx_count=0; uint8_t rx_shift=0;
    std::deque<uint8_t> received;
    std::vector<uint32_t> current(720*480),latest;
    unsigned observed_generation=0,current_generation=0,latest_generation=65535,frame_count=0,checked_lines=0;
    unsigned worst=0;
    auto step=[&]() {
        bool render=!freeze_render && time%6>=3,pixel=(time+phase)%14>=7;
        dut.render_clk=render; dut.pixel_clk=pixel; dut.eval(); time++;
        if(!dut.reset_render && dut.generation!=observed_generation)
            require(dut.raster_y>=480,"scene switched during active video: "+std::to_string(observed_generation)+" -> "+std::to_string(dut.generation)+" y="+std::to_string(dut.video_y)+" x="+std::to_string(dut.video_x));
        observed_generation=dut.generation;
        if(render && !old_render && !dut.reset_render) {
            if(!allow_fault) require(!dut.deadline_error,"unexpected video deadline fault");
            if(dut.render_done && dut.generation) {
                require(dut.actual_cycles<=dut.predicted_max,"budget underestimated actual line "+std::to_string(dut.rendered_y)+" actual "+std::to_string(dut.actual_cycles)+" predicted "+std::to_string(dut.predicted_max));
                worst=std::max(worst,unsigned(dut.actual_cycles)); checked_lines++;
            }
            if(rx_phase<0) { if(!dut.uart_tx) { rx_phase=0; rx_count=31; rx_shift=0; } }
            else if(rx_count) rx_count--;
            else {
                if(rx_phase==0) require(!dut.uart_tx,"UART start");
                else if(rx_phase<=8) rx_shift|=uint8_t(dut.uart_tx)<<(rx_phase-1);
                else { require(dut.uart_tx,"UART stop"); received.push_back(rx_shift); rx_phase=-1; }
                if(rx_phase>=0) { rx_phase++; rx_count=62; }
            }
        }
        if(pixel && !old_pixel && !dut.reset_pixel) {
            require(dut.de==(dut.video_x<720 && dut.video_y<480),"DE alignment");
            require(dut.hsync==!(dut.video_x>=736 && dut.video_x<798),"HS timing");
            require(dut.vsync==!((dut.video_y==488&&dut.video_x>=736)||(dut.video_y>=489&&dut.video_y<494)||(dut.video_y==494&&dut.video_x<736)),"VS timing");
            if(dut.de) {
                if(dut.video_x==0 && dut.video_y==0) current_generation=dut.generation;
                current[dut.video_y*720+dut.video_x]=(unsigned(dut.red)<<16)|(unsigned(dut.green)<<8)|dut.blue;
                if(dut.video_x==719 && dut.video_y==479) {
                    latest=current; latest_generation=current_generation; frame_count++;
                }
            }
        }
        old_render=render; old_pixel=pixel;
    };
    auto clocks=[&](uint64_t count) { for(uint64_t n=0;n<count*6;n++) step(); };
    const unsigned host_bit_clocks=62+phase%3;
    auto send=[&](uint8_t value) {
        dut.uart_rx=0; clocks(host_bit_clocks);
        for(unsigned bit=0;bit<8;bit++) { dut.uart_rx=(value>>bit)&1; clocks(host_bit_clocks); }
        dut.uart_rx=1; clocks(host_bit_clocks);
    };
    dut.reset_render=1; dut.reset_pixel=1; dut.uart_rx=1; clocks(10);
    dut.reset_render=0; dut.reset_pixel=0; clocks(10);
    // A bad UART stop bit must poison only that packet, then a delimiter recovers.
    if(phase==0) {
        dut.uart_rx=0; clocks(63);
        for(unsigned bit=0;bit<8;bit++) { dut.uart_rx=(0x55>>bit)&1; clocks(63); }
        dut.uart_rx=0; clocks(63); dut.uart_rx=1; clocks(252); send(0); clocks(100);
        require(received.empty(),"framing error produced a response");
    }
    std::ifstream commands(argc>2 ? argv[2] : "build/serial.commands"); require(bool(commands),"missing command fixtures");
    std::string line; unsigned command_number=0;
    while(std::getline(commands,line)) {
        std::istringstream input(line); int expected; std::string hex,capture;
        input>>expected>>hex>>capture;
        int expected_count=-1; input>>expected_count;
        received.clear();
        std::vector<uint8_t> packet;
        for(size_t i=0;i<hex.size();i+=2) packet.push_back(std::stoul(hex.substr(i,2),nullptr,16));
        for(auto byte:packet) send(byte);
        std::vector<uint8_t> response;
        uint64_t deadline=time+6ULL*63000000*2;
        if(expected<0) { clocks(expected==-2 ? 6300100 : 10000); require(received.empty(),"bad packet produced response"); continue; }
        for(;;) {
            require(time<deadline,"response timeout, command "+std::to_string(command_number)+" state "+std::to_string(dut.command_state));
            if(received.empty()) { step(); continue; }
            uint8_t byte=received.front(); received.pop_front();
            if(!byte) break;
            response.push_back(byte);
        }
        auto raw=decode(response);
        std::vector<uint8_t> request_bytes(packet.begin(),packet.end()-1);
        auto request=decode(request_bytes);
        require(raw[1]==(request[1]|0x80) && raw[2]==request[2] && raw[3]==request[3],"response sequence/opcode mismatch");
        require(raw[6]==expected,"wrong status command "+std::to_string(command_number)+": got "+std::to_string(raw[6])+" expected "+std::to_string(expected));
        if(expected_count>=0) require(raw[1]==0x82 && raw[10]==expected_count,"replayed draw changed triangle count");
        if(raw[1]==0x92 && expected==0) require(raw[9]+256*raw[10]<1800,"accepted over-budget scene");
        if(capture!="-") {
            unsigned previous_frames=frame_count,expected_generation=dut.generation;
            while(frame_count<previous_frames+1 || latest_generation!=expected_generation) step();
            std::ifstream file(capture,std::ios::binary); require(bool(file),"missing reference capture");
            for(unsigned n=0;n<720*480;n++) {
                unsigned a=file.get(),b=file.get(); require(a<256 && b<256,"short reference");
                unsigned color=a+(b<<8);
                unsigned r=(color>>11)&31,g=(color>>5)&63,bl=color&31;
                unsigned rgb=(((r<<3)|(r>>2))<<16)|(((g<<2)|(g>>4))<<8)|((bl<<3)|(bl>>2));
                require(latest[n]==rgb,"pixel mismatch command "+std::to_string(command_number)+" at "+std::to_string(n)+" actual "+std::to_string(latest[n])+" expected "+std::to_string(rgb));
            }
            std::cout<<"PASS scanout "<<capture<<" generation "<<expected_generation<<std::endl;
        }
        command_number++;
    }
    require(checked_lines>=480,"insufficient budget comparisons");
    if(argc<=2) {
        allow_fault=true; freeze_render=true; clocks(1051050);
        require(dut.deadline_error,"forced starvation did not latch an error");
        freeze_render=false; dut.reset_render=1; dut.reset_pixel=1; dut.uart_rx=1; clocks(10);
        dut.reset_render=0; dut.reset_pixel=0; rx_phase=-1; received.clear(); allow_fault=false;
        clocks(2102100);
        require(!dut.deadline_error && dut.generation==0,"reset failed to recover empty scene");
        require(std::all_of(latest.begin(),latest.end(),[](uint32_t color){return color==0;}),"reset scanout was not black");
        std::cout<<"PASS forced starvation, reset during active video, and recovery to black"<<std::endl;
    }
    std::cout<<"PASS UART scene integration phase "<<phase<<": "<<command_number<<" commands, "<<frame_count<<" video frames, "<<checked_lines<<" bounded lines; max "<<worst<<" cycles"<<std::endl;
}
