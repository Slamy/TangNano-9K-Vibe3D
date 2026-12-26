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

static constexpr unsigned UART_BAUD=3000000;
static constexpr unsigned UART_BIT_CLOCKS=63000000/UART_BAUD;
static void require(bool condition,const std::string& message) { if(!condition) throw std::runtime_error(message); }
static uint16_t crc16(const std::vector<uint8_t>& data,size_t length) {
    uint16_t crc=65535;
    for(size_t n=0;n<length;n++) { crc^=uint16_t(data[n])<<8; for(int j=0;j<8;j++) crc=crc&32768 ? (crc<<1)^0x1021 : crc<<1; }
    return crc;
}
static std::vector<uint8_t> decode(const std::vector<uint8_t>& data,bool check_crc=true) {
    std::vector<uint8_t> raw;
    size_t i=0;
    while(i<data.size()) {
        unsigned code=data[i++]; require(code && i+code-1<=data.size(),"response COBS");
        for(unsigned j=1;j<code;j++) raw.push_back(data[i++]);
        if(code<255 && i<data.size()) raw.push_back(0);
    }
    require(raw.size()>=8,"short response");
    require(raw[0]==1 && raw.size()==size_t(raw[4]+256*raw[5]+8),"response header");
    require(!check_crc || crc16(raw,raw.size()-2)==(raw[raw.size()-2]+256*raw.back()),"response CRC");
    return raw;
}
int main(int argc,char** argv) {
    Verilated::commandArgs(argc,argv);
    Vserial_harness dut;
    uint64_t time=0;
    const unsigned phase=argc>1 ? std::stoul(argv[1])%15 : 0;
    bool old_render=false,old_pixel=false,freeze_render=false,allow_fault=false;
    int rx_phase=-1,rx_count=0; uint8_t rx_shift=0;
    std::deque<uint8_t> received;
    std::vector<uint32_t> current(640*480),latest;
    unsigned observed_generation=0,current_generation=0,latest_generation=65535,frame_count=0,checked_lines=0;
    unsigned worst=0;
    uint64_t overlap_cycles=0, fetch_overlap=0, triple_overlap=0;
    uint64_t state_counts[32]={};
    bool profile_commands=false;
    bool capture_mode=false,capture_all=false,scene_presented=false;
    unsigned captured_frames=0;
    std::string dump_path;
    unsigned cycle_limit=1980;
    for(int i=3;i<argc;i++) {
        std::string arg=argv[i];
        if(arg=="--profile") profile_commands=true;
        else if(arg=="--capture-mode") capture_mode=true;
        else if(arg=="--all-scanouts") capture_all=true;
        else if(arg.rfind("--dump-path=",0)==0) dump_path=arg.substr(12);
        else if(arg.rfind("--max-cycles=",0)==0) cycle_limit=std::stoul(arg.substr(13));
        else throw std::runtime_error("unknown harness option: "+arg);
    }
    require(cycle_limit>0 && cycle_limit<=1980,"invalid cycle limit");
    bool profile_active=false,old_request_ready=false;
    uint64_t request_tick=0,validation_tick=0,wait_tick=0,commit_tick=0,reply_tick=0;
    uint64_t previous_stream_commit=0;
    auto dump_frame=[&](const std::string& path,const std::vector<uint32_t>& pixels) {
        std::ofstream file(path,std::ios::binary|std::ios::trunc);
        require(bool(file),"cannot create scanout dump");
        file<<"P6\n640 480\n255\n";
        std::vector<char> rgb(pixels.size()*3);
        for(size_t i=0;i<pixels.size();i++) {
            rgb[3*i]=char(pixels[i]>>16);rgb[3*i+1]=char(pixels[i]>>8);rgb[3*i+2]=char(pixels[i]);
        }
        file.write(rgb.data(),rgb.size());
        file.close(); require(bool(file),"cannot write scanout dump");
    };
    auto step=[&]() {
        bool render=!freeze_render && time%6>=3,pixel=(time+phase)%15>=7;
        dut.render_clk=render; dut.pixel_clk=pixel; dut.eval(); time++;
        if(!dut.reset_render && dut.generation!=observed_generation)
            require(dut.raster_y>=480,"scene switched during active video: "+std::to_string(observed_generation)+" -> "+std::to_string(dut.generation)+" y="+std::to_string(dut.video_y)+" x="+std::to_string(dut.video_x));
        if(dut.generation!=observed_generation) {
            scene_presented=true;
            if(profile_active) commit_tick=time;
        }
        observed_generation=dut.generation;
        if(render && !old_render && !dut.reset_render) {
            if(profile_active) {
                if(dut.request_ready && !old_request_ready) request_tick=time;
                if(!wait_tick && (dut.command_state & (1u<<19))) {
                    // Descriptor/bin checks end directly at the VBlank wait.
                    wait_tick=time;validation_tick=time;
                }
                if(!reply_tick && dut.reply_ready) reply_tick=time;
            }
            old_request_ready=dut.request_ready;
            require(!(dut.command_state & ((1u<<18)|(1u<<25)|(1u<<26))),"blocking cost prediction state entered");
            if(dut.prep_during_draw) overlap_cycles++;
            if(dut.fetch_during_prepare) fetch_overlap++;
            if(dut.three_stage_overlap) triple_overlap++;
            for(unsigned i=0;i<32;i++) if(dut.command_state & (1u<<i)) state_counts[i]++;
            if(!allow_fault && !capture_mode) require(!dut.deadline_error,"unexpected video deadline fault");
            if(dut.render_done && dut.generation) {
                if(!capture_mode) require(dut.actual_cycles<cycle_limit,"scanline exceeded test cycle limit");
                worst=std::max(worst,unsigned(dut.actual_cycles)); checked_lines++;
            }
            if(rx_phase<0) { if(!dut.uart_tx) { rx_phase=0; rx_count=UART_BIT_CLOCKS/2; rx_shift=0; } }
            else if(rx_count) rx_count--;
            else {
                if(rx_phase==0) require(!dut.uart_tx,"UART start");
                else if(rx_phase<=8) rx_shift|=uint8_t(dut.uart_tx)<<(rx_phase-1);
                else { require(dut.uart_tx,"UART stop"); received.push_back(rx_shift); rx_phase=-1; }
                if(rx_phase>=0) { rx_phase++; rx_count=UART_BIT_CLOCKS-1; }
            }
        }
        if(pixel && !old_pixel && !dut.reset_pixel) {
            require(dut.de==(dut.video_x<640 && dut.video_y<480),"DE alignment");
            require(dut.hsync==!(dut.video_x>=656 && dut.video_x<752),"HS timing");
            require(dut.vsync==!(dut.video_y>=490&&dut.video_y<492),"VS timing");
            if(dut.de) {
                if(dut.video_x==0 && dut.video_y==0) current_generation=dut.generation;
                current[dut.video_y*640+dut.video_x]=(unsigned(dut.red)<<16)|(unsigned(dut.green)<<8)|dut.blue;
                if(dut.video_x==639 && dut.video_y==479) {
                    latest=current; latest_generation=current_generation; frame_count++;
                    if(capture_all && scene_presented) {
                        require(!dump_path.empty(),"all-scanouts requires --dump-path");
                        dump_frame(dump_path+"."+std::to_string(captured_frames)+".ppm",latest);
                        std::cout<<"VIDEO "<<captured_frames++<<" "<<latest_generation<<" "
                                 <<unsigned(dut.deadline_error)<<" "<<unsigned(dut.scanline_clipped)
                                 <<" "<<worst<<std::endl;
                    }
                }
            }
        }
        old_render=render; old_pixel=pixel;
    };
    auto clocks=[&](uint64_t count) { for(uint64_t n=0;n<count*6;n++) step(); };
    // +/- 1/3 render clock per bit tests +/-1.6% baud error at 3 Mbaud.
    // Fractional-clock edges also exercise asynchronous RX synchronization.
    const int host_bit_ticks=int(UART_BIT_CLOCKS*6)+2*(int(phase%3)-1);
    auto host_bit=[&]() { for(int tick=0;tick<host_bit_ticks;tick++) step(); };
    auto send=[&](uint8_t value) {
        dut.uart_rx=0; host_bit();
        for(unsigned bit=0;bit<8;bit++) { dut.uart_rx=(value>>bit)&1; host_bit(); }
        dut.uart_rx=1; host_bit();
    };
    dut.reset_render=1; dut.reset_pixel=1; dut.uart_rx=1; clocks(10);
    dut.reset_render=0; dut.reset_pixel=0; clocks(10);
    // A bad UART stop bit must poison only that packet, then a delimiter recovers.
    if(phase==0) {
        dut.uart_rx=0; clocks(UART_BIT_CLOCKS);
        for(unsigned bit=0;bit<8;bit++) { dut.uart_rx=(0x55>>bit)&1; clocks(UART_BIT_CLOCKS); }
        dut.uart_rx=0; clocks(UART_BIT_CLOCKS); dut.uart_rx=1; clocks(4*UART_BIT_CLOCKS); send(0); clocks(100);
        require(received.empty(),"framing error produced a response");
    }
    const std::string command_path=argc>2 ? argv[2] : "build/serial.commands";
    std::ifstream commands;
    std::istream* command_input=&std::cin;
    if(command_path!="-") { commands.open(command_path); require(bool(commands),"missing command fixtures"); command_input=&commands; }
    std::string line; unsigned command_number=0;
    while(std::getline(*command_input,line)) {
        profile_active=false;
        std::istringstream input(line); int expected; std::string hex,capture;
        input>>expected>>hex>>capture;
        int expected_count=-1,expected_generation=-1,expected_flags=-1; double limit_ms=0;
        input>>expected_count>>expected_generation>>limit_ms>>expected_flags;
        std::string profile_tag;
        input>>profile_tag;
        received.clear();
        if(hex=="delay") { clocks(expected_count);continue; }
        if(hex=="reset") {
            previous_stream_commit=0;
            dut.reset_render=1;dut.reset_pixel=1;dut.uart_rx=1;clocks(10);
            dut.reset_render=0;dut.reset_pixel=0;rx_phase=-1;clocks(10);
            require(dut.generation==0,"reset did not clear stream generation");
            continue;
        }
        std::vector<uint8_t> packet;
        for(size_t i=0;i<hex.size();i+=2) packet.push_back(std::stoul(hex.substr(i,2),nullptr,16));
        uint64_t command_start=time, before[32];
        request_tick=validation_tick=wait_tick=commit_tick=reply_tick=0;
        profile_active=profile_commands;
        std::copy(std::begin(state_counts),std::end(state_counts),before);
        send(0); // Client prefixes commands with a resynchronizing delimiter.
        for(auto byte:packet) send(byte);
        uint64_t sent_time=time;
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
        if(limit_ms>0) require(double(time-command_start)/(6.0*63000.0)<=limit_ms,"stream missed 60 Hz update budget");
        auto raw=decode(response);
        std::vector<uint8_t> request_bytes(packet.begin(),packet.end()-1);
        auto request=decode(request_bytes,false);
        require(raw[1]==(request[1]|0x80) && raw[2]==request[2] && raw[3]==request[3],"response sequence/opcode mismatch");
        require(raw[6]==expected,"wrong status command "+std::to_string(command_number)+": got "+std::to_string(raw[6])+" expected "+std::to_string(expected));
        if(expected_generation>=0) require(dut.generation==expected_generation,"wrong generation command "+std::to_string(command_number));
        if(expected_flags>=0) require(raw[1]==0x82 && raw[9]==expected_flags,"wrong staged scene flags");
        if(expected_count>=0) {
            if(raw[1]==0x81) require(raw[8]==expected_count,"HELLO primitive capacity mismatch");
            else require(raw[1]==0x82 && raw[10]==expected_count,"replayed draw changed triangle count");
        }
        if(profile_commands && raw[1]==0x92 && raw[6]==0)
            std::cout<<"ACCEPT prediction=unavailable"<<std::endl;
        if(profile_commands && raw[1]==0x92 && raw[6]==6)
            std::cout<<"REJECT clocks="<<(raw[7]+256*raw[8])<<" line="<<(raw[9]+256*raw[10])<<std::endl;

        if(raw[1]==0x81 && raw[6]==0) {
            require(raw.size()==24,"HELLO length");
            require(raw[10]+256*raw[11]==dut.render_width,"HELLO render width");
            unsigned baud=unsigned(raw[14])|(unsigned(raw[15])<<8)|(unsigned(raw[16])<<16)|(unsigned(raw[17])<<24);
            require(baud==UART_BAUD,"HELLO baud does not match test transport");
        }
        if(raw[1]==0x83 && raw[6]==0) require(raw.size()==11 && raw[7]==255 && raw[8]==255,"wrong feature response");
        if((raw[1]==0x92 || raw[1]==0x96) && raw[6]==0)
            require(raw[9]==255 && raw[10]==255 && raw[11]==255 && raw[12]==255,"prediction must be marked unavailable");
        if(profile_commands && (request[1]==0x10 || request[1]==0x14 || request[1]==0x12 || request[1]==0x16)) {
            auto ms=[](uint64_t ticks) { return double(ticks)/(6.0*63000.0); };
            auto cycles_ms=[&](unsigned i) { return double(state_counts[i]-before[i])/63000.0; };
            auto interval=[&](uint64_t begin,uint64_t end) { return begin && end>=begin ? ms(end-begin) : -1.; };
            std::cout<<"PROFILE op="<<unsigned(request[1])<<" bytes="<<(packet.size()+1)
                     <<" wire_ms="<<ms(sent_time-command_start)<<" total_ms="<<ms(time-command_start)
                     <<" setup_ms="<<cycles_ms(7)+cycles_ms(8)
                     <<" validation_ms="<<cycles_ms(18)+cycles_ms(25)+cycles_ms(26)
                     <<" vblank_wait_ms="<<cycles_ms(19)
                     <<" request_ms="<<interval(command_start,request_tick)
                     <<" range_ms="<<interval(request_tick,validation_tick)
                     <<" admission_ms="<<interval(validation_tick,wait_tick)
                     <<" present_wait_ms="<<interval(wait_tick,commit_tick)
                     <<" ack_ms="<<interval(commit_tick,time)
                     <<" ack_encode_tx_ms="<<interval(reply_tick,time)
                     <<" frame_interval_ms="<<interval(previous_stream_commit,commit_tick)
                     <<" tag="<<profile_tag<<std::endl;
        }
        if(request[1]==0x16 && commit_tick) previous_stream_commit=commit_tick;
        if(capture=="ack" && raw[6]==0) {
            std::cout<<"ACK "<<unsigned(dut.generation)<<std::endl;
            command_number++;continue;
        }
        if(capture!="-" && raw[6]==0) {
            unsigned previous_frames=frame_count,expected_generation=dut.generation;
            while(frame_count<previous_frames+1 || latest_generation!=expected_generation) step();
            if(capture=="dump") {
                require(!dump_path.empty(),"dump requires --dump-path");
                if(!capture_all) dump_frame(dump_path,latest);
                std::cout<<"CAPTURE "<<expected_generation<<" "<<unsigned(dut.deadline_error)
                         <<" "<<unsigned(dut.scanline_clipped)<<" "<<worst<<std::endl;
                command_number++;continue;
            }
            if(capture=="cutoff") {
                require(dut.scanline_clipped,"overload did not report clipping");
                require(latest[0]!=latest[639],"overload did not leave a partial span");
                for(unsigned y=0;y<480;y++) for(unsigned x=0;x<640;x++) {
                    unsigned expected=y<96 ? latest[x] : 0x102010;
                    require(latest[y*640+x]==expected,"cutoff corrupted an adjacent line");
                }
                std::cout<<"PASS bounded partial spans and clean adjacent lines"<<std::endl;
                command_number++;continue;
            }
            std::ifstream file(capture,std::ios::binary); require(bool(file),"missing reference capture");
            for(unsigned n=0;n<640*480;n++) {
                // Source sample for output x is floor((2*x+1)/5); seek only
                // within the current line to verify every repeated pixel.
                file.seekg(n*2,std::ios::beg);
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
    std::cout<<"PASS UART scene integration phase "<<phase<<": "<<command_number<<" commands, "<<frame_count<<" video frames, "<<checked_lines<<" bounded lines; max "<<worst<<" cycles; "<<overlap_cycles<<" preparation/pixel overlap clocks; "<<fetch_overlap<<" fetch/prepare overlap clocks; "<<triple_overlap<<" triple overlap clocks"<<std::endl;
}
