# Show once: how to start the Lopsi GUI on tty1
H="$HOME/.cache/lopsi-tty-hinted"
if [ ! -f "$H" ] && [ -w "${HOME%/*}" ]; then
	mkdir -p "$(dirname "$H")" 2>/dev/null && touch "$H" 2>/dev/null
	echo ""
	echo "  Lopsi — type:  startx  (then open xterm: right-click desktop → Terminals, or use menu)"
	echo ""
fi
