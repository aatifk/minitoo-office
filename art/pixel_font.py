"""Fixed bitmap alphabet and numerals shared by the MiniToo faces."""
FONT = {
    "0":"01110/10001/10011/10101/11001/10001/01110","1":"010/110/010/010/010/010/111","2":"01110/10001/00001/00010/00100/01000/11111",
    "3":"11110/00001/00001/01110/00001/00001/11110","4":"00010/00110/01010/10010/11111/00010/00010","5":"11111/10000/10000/11110/00001/00001/11110",
    "6":"01110/10000/10000/11110/10001/10001/01110","7":"11111/00001/00010/00100/01000/01000/01000","8":"01110/10001/10001/01110/10001/10001/01110","9":"01110/10001/10001/01111/00001/00001/01110",
    "A":"01110/10001/10001/11111/10001/10001/10001","B":"11110/10001/10001/11110/10001/10001/11110","C":"01111/10000/10000/10000/10000/10000/01111",
    "D":"11110/10001/10001/10001/10001/10001/11110","E":"11111/10000/10000/11110/10000/10000/11111","F":"11111/10000/10000/11110/10000/10000/10000",
    "G":"01111/10000/10000/10111/10001/10001/01111","H":"10001/10001/10001/11111/10001/10001/10001","I":"111/010/010/010/010/010/111",
    "J":"00111/00010/00010/00010/00010/10010/01100","K":"10001/10010/10100/11000/10100/10010/10001","L":"10000/10000/10000/10000/10000/10000/11111",
    "M":"10001/11011/10101/10101/10001/10001/10001","N":"10001/11001/11001/10101/10011/10011/10001","O":"01110/10001/10001/10001/10001/10001/01110",
    "P":"11110/10001/10001/11110/10000/10000/10000","Q":"01110/10001/10001/10001/10101/10010/01101","R":"11110/10001/10001/11110/10100/10010/10001",
    "S":"01111/10000/10000/01110/00001/00001/11110","T":"11111/00100/00100/00100/00100/00100/00100","U":"10001/10001/10001/10001/10001/10001/01110",
    "V":"10001/10001/10001/10001/10001/01010/00100","W":"10001/10001/10001/10101/10101/11011/10001","X":"10001/10001/01010/00100/01010/10001/10001",
    "Y":"10001/10001/01010/00100/00100/00100/00100","Z":"11111/00001/00010/00100/01000/10000/11111",
    "+":"000/010/010/111/010/010/000"," ":"00/00/00/00/00/00/00","?":"01110/10001/00001/00010/00100/00000/00100",
    ":":"0/0/1/0/0/1/0",".":"0/0/0/0/0/0/1",",":"00/00/00/00/00/01/10","!":"1/1/1/1/1/0/1","'":"1/1/0/0/0/0/0",
    "-":"000/000/000/111/000/000/000","/":"00001/00001/00010/00100/01000/10000/10000",
    "%":"11001/11010/00010/00100/01000/01011/10011","&":"01100/10010/10100/01000/10101/10010/01101",
    "#":"01010/01010/11111/01010/11111/01010/01010","(":"01/10/10/10/10/10/01",")":"10/01/01/01/01/01/10",
}
# Chat titles and alert text arrive as free text. Anything the alphabet lacks becomes a space.
SUBSTITUTES = str.maketrans({"\u2019":"'","\u2018":"'","\u2014":"-","\u2013":"-","_":" ","\u00b7":" ","|":" "})
def clean(value):
    text=str(value or "").translate(SUBSTITUTES).upper()
    return " ".join("".join(ch if ch in FONT else " " for ch in text).split())
def width(value,size=1):
    return (sum(len(FONT[ch].split("/")[0])+1 for ch in value)-1)*size if value else 0
DANGLING = {"A","AN","AND","AT","BY","FOR","FROM","IN","OF","ON","OR","THE","TO","WITH","-","&"}
def fit(value,pixels,size=1):
    """Trim on a word boundary so a long title never ends mid-word or on a dangling 'for'."""
    text=clean(value)
    if width(text,size)<=pixels:
        return text
    while width(text,size)>pixels and " " in text:
        text=text.rsplit(" ",1)[0]
    while " " in text and text.rsplit(" ",1)[1] in DANGLING:
        text=text.rsplit(" ",1)[0]
    while width(text,size)>pixels:
        text=text[:-1]
    return text.rstrip(" ,-:")
def wrap(value,pixels,lines=2,size=1):
    """Break text over a few short lines. The last line is trimmed like fit()."""
    words=clean(value).split(); out=[]
    while words and len(out)<lines-1:
        line=""
        while words and width((line+" "+words[0]).strip(),size)<=pixels:
            line=(line+" "+words.pop(0)).strip()
        if not line:
            break  # one word longer than the line: let fit() cut it
        out.append(line)
    if words:
        out.append(fit(" ".join(words),pixels,size))
    return out
def label(d,x,y,value,color,size=1):
    for character in value:
        rows=FONT[character].split("/")
        for row, line in enumerate(rows):
            for col, on in enumerate(line):
                if on=="1":
                    d.rectangle((x+col*size,y+row*size,x+(col+1)*size-1,y+(row+1)*size-1),fill=color)
        x+=(len(rows[0])+1)*size
    return x
def right(d,x,y,value,color,size=1):
    """Draw text that ends at x."""
    return label(d,x-width(value,size)+1,y,value,color,size)
def centre(d,y,value,color,size=1,left=0,right_edge=159):
    return label(d,left+(right_edge-left+1-width(value,size))//2,y,value,color,size)