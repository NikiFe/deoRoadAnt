# Spec for deRoadAnt

deoRoadAnt is a software solution that utilizes open data for correlating and analyzing traffic data in connection with emotional mapping as well as other factors (such as parking space availability, road importance for overall structure, road quality, lane count, number of intersections along the way and more). One of the defining features is the ability to simulate driver behavior upon changes to the road structure (such as road segments being closed off, scenery and perception of the road changing, etc.)

The program utilizes a combination of Rust for backend that needs to be fast in real-time, Python for data analysis that Rust doesn't allow as easily (utilizing optimized libraries and any possible machine learning), and [UNDECIDED] for frontend work.
