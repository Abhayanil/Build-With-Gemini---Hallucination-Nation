import { Composition } from "remotion";
import { BoloDemo } from "./BoloDemo";
import { totalFrames } from "./timing";

const FPS = 30;

export const RemotionRoot: React.FC = () => {
  return (
    <>
      <Composition
        id="BoloDemo"
        component={BoloDemo}
        durationInFrames={totalFrames(FPS)}
        fps={FPS}
        width={1920}
        height={1080}
      />
    </>
  );
};
